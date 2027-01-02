"""``profiler-client app``: a page on this machine that prepares trace files,
sends the dataset to Openly7 and shows the report with your names restored.

The page is served on 127.0.0.1 only, on a port picked at start. Opening the
address printed at start (``/?t=<token>``) swaps the one-time token in the
address for a cookie; every other request needs that cookie, a ``Host`` of
this address (so a web page that rebinds a domain to 127.0.0.1 is refused) and,
to change anything, an ``Origin`` of this page. Your trace files are copied to
a temporary folder that is deleted when the app stops. The report is kept on this
machine for My reports (``kept.py``). The name list and event references are kept as ``prepare`` keeps them, so ``open`` and
``show-event`` work on the report later. The Openly7 client token you type is
kept in memory only, and so is the key of your own LLM on the Analyze page
(``llm.py``), which this page never sends to Openly7.
"""

from __future__ import annotations

import errno
import hmac
import json
import os
import re
import secrets
import shutil
import signal
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
import zipfile
import zlib
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import compare, connect, declare, kept, llm, run_task, workdirs
from . import prices as token_prices
from .analyze import Analyze
from .cli import parse_report, prepare_dataset, prepare_readiness, repeated_line, report_title, restore_names
from .dataset import EVENTS, NOT_TRACES, SPARE, Intake, PrepareError, read_sealed, what_is_sent
from .names import Names
from .page import analyze_page, app_page, compare_page, reports_page
from .pseudonym import Pseudonymizer, new_key
from .report import keep_last_report, read_name_lists, render_html

# each app's cookie is named for its port (AppServer.cookie): browsers share cookies between the ports of one host
COOKIE = "pc_session"
MAX_RAW_BYTES = 2 * 1024**3  # all trace files of one dataset, as copied to the temporary folder
MAX_JSON_BYTES = 64 * 1024
UNWATCHED = 10  # seconds without the page asking, after which the app itself asks whether the report is ready
MAX_ZIP_FILES = 20_000  # trace files in one ZIP
TRACE_SUFFIXES = (".json", ".jsonl")
# why a file was left out, on the send screen
LEFT_OUT = {"INPUT_EMPTY": "empty", "NO_EVENTS": "no LLM or tool calls", "DUPLICATE_FILE": "same content as another file",
            "INPUT_NOT_JSON": "not JSON", "FORMAT_UNSUPPORTED": "not a supported trace format"}
# a refused request's body up to this size is read and dropped before the refusal is sent: closing with unread
# data resets the connection on Windows, and the sender then sees a network error instead of the 403
MAX_DISCARD_BYTES = 1024 * 1024
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
CLIENT_TOKEN = re.compile(r"pc_[A-Za-z0-9_-]{1,200}")


def trust_line(keep_names: bool = False, fingerprint: bool = False) -> str:
    """What leaves this machine, in one sentence, from docs/what-is-sent.md.
    With both options off it is the sentence the Openly7 landing page shows."""
    sent = ["numbers", "the order of calls", "public names such as model ids"]
    if keep_names:
        sent.append("your workflow, agent, step and tool names as they are")
    if fingerprint:
        sent.append("one fingerprint (no text) per model call")
    rest = "pseudonyms of everything else, made" if keep_names else "pseudonyms made"
    return ("Your prompts, replies and code are not sent to us. "
            f"We receive {', '.join(sent)}, and {rest} with a key only you hold.")
PAGE_CSP = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; "
            "img-src data:; font-src data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


class RemoteError(Exception):
    """The Openly7 site refused a request or couldn't be reached."""


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    # a redirect would resend the client token to wherever it points
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise RemoteError(f"the server answered with a redirect ({code}); check --server")


def server_origin(url: str) -> str:
    """``url`` as an origin to send to: https, or http to this machine."""
    parts = urllib.parse.urlsplit(url.strip())
    if parts.scheme not in ("https", "http") or not parts.hostname or parts.path not in ("", "/") \
            or parts.query or parts.fragment or parts.username or parts.password:
        raise ValueError(f"--server must be a site address like https://openly7.com, not {url!r}")
    if parts.scheme == "http" and parts.hostname not in LOCAL_HOSTS:
        raise ValueError("--server must use https unless it is on this machine")
    return f"{parts.scheme}://{parts.netloc}"


def safe_name(name: str) -> str:
    """A file's base name, as a single safe path part."""
    base = name.replace("\\", "/").rsplit("/", 1)[-1].strip()
    base = re.sub(r"[^A-Za-z0-9._ -]", "_", base)[:200].strip()
    if base in ("", ".", ".."):
        raise ValueError("a file needs a name")
    return base


def given_files(paths: list[str]) -> list[tuple[Path, str]]:
    """The trace files at ``paths`` (files, ZIPs or folders) and what the page calls each. Of a folder, only what
    can be a trace, as when it is chosen on the page; symlinks are refused, and left out inside a folder."""
    found: list[tuple[Path, str]] = []
    for text in paths:
        path = Path(os.path.abspath(os.path.expanduser(text)))
        if path.is_symlink():
            raise ValueError(f"{text} is a symlink; give the file or folder itself")
        if path.is_dir():
            before = len(found)
            for folder, inside, names in os.walk(path):
                inside.sort()
                for name in sorted(names):
                    file = Path(folder, name)
                    if name.lower().endswith((*TRACE_SUFFIXES, ".zip")) and not name.startswith(".") \
                            and file.is_file() and not file.is_symlink():
                        found.append((file, f"{path.name}/{file.relative_to(path).as_posix()}"))
                if len(found) > MAX_ZIP_FILES:
                    raise ValueError(f"{text} has more than {MAX_ZIP_FILES:,} trace files; give a smaller folder")
            if len(found) == before:
                raise ValueError(f"{text} has no .json, .jsonl or .zip file")
        elif path.is_file():
            found.append((path, path.name))
        else:
            raise ValueError(f"there is no file or folder {text}")
    return list({file: (file, label) for file, label in found}.values())


class Openly7:
    """The few calls to the Openly7 API the app makes, with a client token."""

    def __init__(self, origin: str, token: str) -> None:
        self.origin, self.token = origin, token
        self._open = urllib.request.build_opener(_NoRedirects).open

    def _call(self, method: str, path: str, body: bytes | None = None, content_type: str | None = None,
              idempotent: bool = False) -> bytes:
        headers = {"Authorization": f"Bearer {self.token}", "Accept": "application/json"}
        if content_type:
            headers["Content-Type"] = content_type
        if idempotent:
            headers["Idempotency-Key"] = secrets.token_hex(16)
        req = urllib.request.Request(self.origin + path, data=body, method=method, headers=headers)
        try:
            with self._open(req, timeout=300) as response:
                return response.read()
        except urllib.error.HTTPError as exc:
            raise RemoteError(_refusal(exc)) from None
        except urllib.error.URLError as exc:
            raise RemoteError(f"could not reach {self.origin}: {exc.reason}") from None

    def upload(self, dataset: Path) -> dict:
        boundary = secrets.token_hex(16)
        body = (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{EVENTS}"\r\n'
                "Content-Type: application/x-ndjson\r\n\r\n").encode() + dataset.read_bytes() \
            + f"\r\n--{boundary}--\r\n".encode()
        (stored,) = json.loads(self._call("POST", "/api/files", body, f"multipart/form-data; boundary={boundary}",
                                          idempotent=True))["files"]
        return stored

    def start_overview(self, file_id: str, prices: list[float] | dict[str, list[float]] | None,
                       changing: list[str] | None = None, reading: list[str] | None = None) -> dict:
        params: dict = {"kind": "overview"}
        if prices:
            params["token_prices"] = prices
        if changing or reading:  # the tools that change something, or only read, as the dataset names them (see declare.py)
            params["context"] = declare.context(changing or [], reading)
        return json.loads(self._call("POST", f"/api/files/{urllib.parse.quote(file_id)}/jobs",
                                     json.dumps(params).encode(), "application/json", idempotent=True))

    def job(self, job_id: str) -> dict:
        return json.loads(self._call("GET", f"/api/jobs/{urllib.parse.quote(job_id)}"))

    def result(self, result_id: str) -> bytes:
        return self._call("GET", f"/api/results/{urllib.parse.quote(result_id)}")


def _refusal(exc: urllib.error.HTTPError) -> str:
    if exc.code == 401:
        return "Openly7 refused the client token; make a new one on the site and try again"
    try:
        detail = json.loads(exc.read(MAX_JSON_BYTES)).get("detail")
    except (ValueError, AttributeError):
        detail = None
    if isinstance(detail, dict):
        detail = detail.get("message")
    return f"Openly7 answered {exc.code}" + (f": {detail}" if isinstance(detail, str) else "")


class Session:
    """What one run of the app holds: the files chosen, the dataset made
    from them, the job and the report. One user, so one lock."""

    def __init__(self, workdir: Path, origin: str, prices: token_prices.Prices | None = None,
                 given: list[tuple[Path, str]] | None = None) -> None:
        self.lock = threading.Lock()
        self.given = given or []  # the files named on the command line, until others are chosen on the page
        self.workdir, self.origin = workdir, origin
        self.prices = prices  # from --prices-file, as the trace names the models
        self.prices_param: list[float] | dict[str, list[float]] | None = None  # as the dataset names them
        self.raw = workdir / "raw"
        self.raw_bytes = 0
        self.names: dict[Path, str] = {}  # each copied file, as the person knows it
        self.datasets = 0
        self.files_name = ""  # what the files of the dataset are called together: the report's first name
        self.dataset: Path | None = None
        self.tools: list[dict] = []  # the dataset's tools, for the person to check (declare.tools)
        self.remote: Openly7 | None = None
        self.job_id: str | None = None
        self.report_json: bytes | None = None
        self.report_html: str | None = None
        self.asked = 0.0  # when the job was last asked about

    def clear_raw(self) -> None:
        shutil.rmtree(self.raw, ignore_errors=True)
        self.raw_bytes = 0
        self.names = {}

    def _new_raw(self, name: str) -> Path:
        folder = self.raw / f"{len(self.names):06d}"  # its own folder, so two files can share a name
        folder.mkdir(parents=True, mode=0o700)
        path = folder / safe_name(name)
        self.names[path] = name
        return path

    def add_raw(self, name: str, length: int, body) -> None:
        if length > MAX_RAW_BYTES - self.raw_bytes:
            raise ValueError(f"the files chosen are larger than {MAX_RAW_BYTES // 1024**3} GB in all")
        path = self._new_raw(name)
        with open(path, "xb") as out:
            left = length
            while left:
                chunk = body.read(min(left, 1024 * 1024))
                if not chunk:
                    raise ValueError("the file was cut short")
                out.write(chunk)
                left -= len(chunk)
        if name.lower().endswith(".zip"):
            self._unzip(path)
        else:
            self.raw_bytes += length

    def _unzip(self, archive: Path) -> None:
        """Replace a copied ZIP by the trace files in it. Each is copied under
        a name of its own, so a path in the ZIP can't place it elsewhere, and
        counted as it is read, so what the ZIP says of its size isn't trusted."""
        label = self.names.pop(archive)
        try:
            with zipfile.ZipFile(archive) as z:
                inside = [m for m in z.infolist() if not m.is_dir() and m.filename.lower().endswith(TRACE_SUFFIXES)
                          and not m.filename.startswith("__MACOSX/") and not m.filename.rsplit("/", 1)[-1].startswith(".")]
                if not inside:
                    raise ValueError(f"{label} has no .json or .jsonl file")
                if len(inside) > MAX_ZIP_FILES:
                    raise ValueError(f"{label} has more than {MAX_ZIP_FILES:,} trace files")
                self.names[archive] = label  # keeps its number taken
                for member in inside:
                    with z.open(member) as source, open(self._new_raw(f"{label}/{member.filename}"), "xb") as out:
                        while chunk := source.read(1024 * 1024):
                            self.raw_bytes += len(chunk)
                            if self.raw_bytes > MAX_RAW_BYTES:
                                raise ValueError(f"the files chosen are larger than {MAX_RAW_BYTES // 1024**3} GB in all")
                            out.write(chunk)
        except (zipfile.BadZipFile, zlib.error, EOFError):
            raise ValueError(f"{label} can't be read as a ZIP file") from None
        except (NotImplementedError, RuntimeError):  # encrypted, or packed in a way Python can't read
            raise ValueError(f"{label} is locked with a password or packed in an unusual way; unzip it first") from None
        finally:
            archive.unlink()

    def add_given(self) -> None:
        """Copy the files named on the command line, as the page copies the ones chosen on it."""
        self.clear_raw()
        for path, label in self.given:
            with open(path, "rb") as body:
                self.add_raw(label, os.fstat(body.fileno()).st_size, body)

    def prepare(self, keep_names: bool, llm_inputs: bool) -> dict:
        paths = [p for p in self.names if p.exists()]  # in the order they were added; an opened ZIP is gone
        if not paths:
            raise ValueError("choose at least one trace file")
        self.datasets += 1
        output = self.workdir / f"dataset-{self.datasets}"
        key = new_key() if self.prices else None  # held only to name the priced models as this dataset does
        options = {"key": key} if key else {}
        intake, known = Intake(), dict(self.names)
        try:
            manifest, events = prepare_dataset(paths, output, keep_names=keep_names, llm_inputs=llm_inputs,
                                               skip=SPARE | NOT_TRACES, intake=intake, **options)
        except PrepareError as exc:  # name the file as the person knows it, not where it was copied
            text = str(exc)
            for path in paths:
                text = text.replace(str(path), known[path])
            raise ValueError(text) from None
        finally:
            self.clear_raw()
        self.dataset, self.tools = None, []  # nothing is sent until this dataset's tools are checked
        payload = (output / EVENTS).read_bytes()
        tools = declare.tools(events, read_name_lists(payload_sha256=read_sealed(payload)[0]["payload_sha256"]),
                              declare.read_answers())
        self.dataset, self.tools, self.job_id, self.report_json, self.report_html = (
            output / EVENTS, tools, None, None, None)
        if self.prices:  # a model outside the public vocabulary is a pseudonym in the events, so its price is too
            self.prices_param = token_prices.as_param(token_prices.keyed(self.prices, Names(Pseudonymizer(key)).model))
        out = {p for p, _, _ in intake.left_out}
        self.files_name = kept.files_name([known[p] for p in paths if p not in out])
        check, can_estimate_cost = prepare_readiness(manifest, events, manifest["files"])
        return {"check": check, "events": manifest["events"],
                "files": manifest["files"],
                "left_out": [{"name": known[p], "why": LEFT_OUT[code]} for p, code, _ in intake.left_out],
                "repeated": repeated_line(intake.repeated) if intake.repeated else None,
                "sessions": manifest["sessions"], "kept_names": manifest["kept_names"],
                "prices_file": sorted(self.prices) if self.prices else None,
                # tokens but no cost, and no --prices-file: the page asks for the two prices
                "needs_prices": can_estimate_cost and not self.prices,
                "sent": what_is_sent(payload), "changing_tools": len(manifest["changing_tools"]),
                "tools": [{k: v for k, v in row.items() if k != "tool"} for row in tools],
                "trust": trust_line(keep_names, llm_inputs)}

    def listed(self, text: str) -> dict:
        """A list of tools the person loaded (``declare.parse_list``), by each tool's place in the table."""
        said = declare.parse_list(text)
        found = {str(i): said[r["name"]] for i, r in enumerate(self.tools) if r["name"] in said and not r["fixed"]}
        return {"tools": found, "absent": len(said.keys() - {r["name"] for r in self.tools})}

    def _approved(self, given) -> dict[str, str]:
        """What the person approved in the table, by each tool's real name. ``given`` is by its place there."""
        if not isinstance(given, dict):
            raise TypeError("send the approved tools as an object")
        said = {}
        for place, operation in given.items():
            if not (place.isascii() and place.isdigit() and int(place) < len(self.tools)) or operation not in declare.OPERATIONS:
                raise ValueError("the list of tools doesn't match this dataset; prepare the files again")
            if not self.tools[int(place)]["fixed"]:
                said[self.tools[int(place)]["name"]] = operation
        return said

    def submit(self, token: str, prices: list[float] | None, tools: dict | None = None) -> dict:
        if self.dataset is None:
            raise ValueError("prepare the files first")
        if self.prices:
            if prices is not None:
                raise ValueError("the prices come from --prices-file; leave the two price boxes empty")
            prices = self.prices_param
        if not CLIENT_TOKEN.fullmatch(token):
            raise ValueError("a client token starts with pc_; make one on the Openly7 site")
        said = self._approved(tools or {})
        declare.keep_answers(self.tools, said)
        # a name that says it writes counts as writing until the person says it only reads
        writes = [r["tool"] for r in self.tools if said.get(r["name"]) == "write"
                  or (said.get(r["name"]) != "read" and declare.changes_something(r["name"]))]
        reads = [r["tool"] for r in self.tools if said.get(r["name"]) == "read"]
        self.remote = Openly7(self.origin, token)
        stored = self.remote.upload(self.dataset)
        if stored.get("status") != "READY":
            raise RemoteError(f"Openly7 did not accept the dataset: {stored.get('reason') or stored.get('status')}")
        job = self.remote.start_overview(stored["id"], prices, sorted(writes), sorted(reads))
        self.job_id, self.report_json, self.report_html = job["id"], None, None
        print("Sent. Openly7 is making the report.", flush=True)
        self.asked = time.monotonic()
        threading.Thread(target=self._wait_for_report, args=(self.job_id,), daemon=True).start()
        return {"status": job["status"]}

    def _wait_for_report(self, job_id: str) -> None:
        """Fetch and keep the report also when its page was closed before it was ready. The page asks for it every
        few seconds, and then there is nothing to do here."""
        refused = 0
        while refused < 30:  # a site that can't be reached is tried for some minutes
            time.sleep(UNWATCHED)
            with self.lock:
                if self.job_id != job_id or self.report_html is not None:
                    return
                if time.monotonic() - self.asked < UNWATCHED:
                    continue
                try:
                    if self.status()["status"] in ("COMPLETED", "FAILED", "EXPIRED", "CANCELLED"):
                        return
                    refused = 0
                except (RemoteError, ValueError, TypeError, OSError):
                    refused += 1

    def status(self) -> dict:
        if self.report_html is not None:
            return {"status": "COMPLETED", "report": True}
        if self.remote is None or self.job_id is None:
            given = {"files": len(self.given), "name": self.given[0][1],
                     "bytes": sum(path.stat().st_size for path, _ in self.given)} if self.given else None
            return {"status": None, "given": given}
        self.asked = time.monotonic()
        job = self.remote.job(self.job_id)
        if job["status"] == "COMPLETED" and job.get("result_id"):
            raw = self.remote.result(job["result_id"])
            report, found, _, hashes, _ = restore_names(parse_report(raw))
            with kept.LOCK:
                kept.adopt_last()
                keep_last_report(raw)  # for `mcp`: what the user asks their coding agent about
                stays = kept.keep(raw, kept.name_for(self.files_name, report), hashes)
            if not stays:
                print("The report could not be saved in My reports. Use Download JSON to keep it.", flush=True)
            self.report_json = raw
            self.report_html = render_html(report, report_title(report, "Your report"),
                                           restored=len(found), app=True)
            # a coding agent that started the app waits for this line
            print("The report is ready, and opens in the browser.", flush=True)
            return {"status": "COMPLETED", "report": True}
        if job["status"] in ("FAILED", "EXPIRED", "CANCELLED"):
            print(f"There is no report: the analysis {job['status'].lower()}. The page says more.", flush=True)
        return {"status": job["status"], "error": job.get("error")}


    def drop(self, report: str) -> None:
        """Let go of the report made here when it is the one the user deleted, and don't fetch it again."""
        if self.report_json is not None and kept.report_id(self.report_json) == report:
            with self.lock:
                self.job_id = self.report_json = self.report_html = None


def kept_report(report: str) -> str:
    """The page of a report in My reports. It becomes the report shown last, which Analyze and `mcp` read."""
    raw = kept.read(report)
    data, found, _, _, _ = restore_names(parse_report(raw))
    page = render_html(data, kept.name_of(report), restored=len(found), app=True, kept=report)
    if kept.last_id() != report:  # the same one again would start the chat about it over
        kept.adopt_last()
        keep_last_report(raw)
    return page


def kept_reports() -> dict:
    """My reports, and which one was shown last."""
    kept.adopt_last()
    last, reports = kept.last_id(), kept.listed()
    return {"reports": reports, "last": last if any(r["id"] == last for r in reports) else None}


class AppServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port: int, session: Session) -> None:
        super().__init__(("127.0.0.1", port), Handler)
        self.session = session
        self.connecting = threading.Lock()
        self.analyze = Analyze()
        self.token = secrets.token_urlsafe(32)
        self.hosts = {f"127.0.0.1:{self.server_port}", f"localhost:{self.server_port}"}

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_port}/?t={self.token}"

    @property
    def cookie(self) -> str:
        """This app's own cookie name, so a second app open in the same browser doesn't replace its cookie."""
        return f"{COOKIE}_{self.server_port}"

    def handle_error(self, request, client_address) -> None:
        """A tab that was closed or reloaded before its answer came is no error: print nothing. Anything else is
        printed as usual."""
        if not isinstance(sys.exc_info()[1], ConnectionError):
            super().handle_error(request, client_address)


class Handler(BaseHTTPRequestHandler):
    server: AppServer
    protocol_version = "HTTP/1.1"

    def log_message(self, format, *args):  # the start address holds the token; log nothing
        pass

    def _send(self, code: int, body: bytes = b"", content_type: str = "text/plain; charset=utf-8",
              headers: dict | None = None) -> None:
        self.send_response(code)
        for key, value in {"Content-Type": content_type, "Content-Length": str(len(body)),
                           "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                           "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer",
                           "Content-Security-Policy": PAGE_CSP, **(headers or {})}.items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, data: dict) -> None:
        self._send(code, json.dumps(data).encode(), "application/json")

    def _allowed(self) -> bool:
        host = self.headers.get("Host", "")
        if host not in self.server.hosts:
            return False
        if self.command not in ("GET", "HEAD") and self.headers.get("Origin") != f"http://{host}":
            return False
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
        except Exception:  # noqa: BLE001 -- a malformed cookie header is just no cookie
            return False
        sent = cookie.get(self.server.cookie)
        return sent is not None and hmac.compare_digest(sent.value.encode(), self.server.token.encode())

    def _route(self) -> None:
        url = urllib.parse.urlsplit(self.path)
        query = urllib.parse.parse_qs(url.query)
        if self.command == "GET" and url.path == "/" and "t" in query:
            # the start address: swap its token for a cookie and drop it from the address bar
            if self.headers.get("Host", "") in self.server.hosts \
                    and hmac.compare_digest(query["t"][0].encode(), self.server.token.encode()):
                return self._send(303, headers={"Location": "/", "Set-Cookie":
                                                f"{self.server.cookie}={self.server.token}; HttpOnly; SameSite=Strict; Path=/"})
            return self._send(403, b"this address is not this app's; use the one profiler-client app printed")
        if not self._allowed():
            self.close_connection = True
            self._discard_body()
            return self._send(403, b"open the address profiler-client app printed")
        session = self.server.session
        route = (self.command, url.path)
        try:
            if route == ("GET", "/"):
                return self._send(200, app_page().encode(),
                                  "text/html; charset=utf-8")
            if route == ("GET", "/analyze"):
                return self._send(200, analyze_page().encode(), "text/html; charset=utf-8")
            if route == ("GET", "/reports"):
                return self._send(200, reports_page().encode(), "text/html; charset=utf-8")
            if route == ("GET", "/compare"):
                return self._send(200, compare_page().encode(), "text/html; charset=utf-8")
            if route == ("GET", "/api/reports"):
                with kept.LOCK:
                    return self._json(200, kept_reports())
            if url.path in ("/report", "/report.json") and self.command == "GET" and "id" in query:
                return self._kept(url.path, query["id"][0])
            if route == ("GET", "/api/llm"):
                return self._json(200, self.server.analyze.state())
            if route == ("GET", "/report"):
                if session.report_html is None:
                    return self._send(404, b"no report yet")
                return self._send(200, session.report_html.encode(), "text/html; charset=utf-8")
            if route == ("GET", "/report.json"):
                if session.report_json is None:
                    return self._send(404, b"no report yet")
                return self._send(200, session.report_json, "application/json",
                                  {"Content-Disposition": 'attachment; filename="report.json"'})
            if route == ("PUT", "/api/raw"):
                length = int(self.headers.get("Content-Length") or -1)
                if length < 0:
                    raise ValueError("send the file with its length")
                with session.lock:
                    session.given = []
                    session.add_raw(query.get("name", [""])[0], length, self.rfile)
                return self._json(200, {"ok": True})
            if route == ("GET", "/api/connect"):
                return self._json(200, connect.state())
            if self.command == "POST" and url.path.startswith("/api/"):
                body = self._body()
                if url.path == "/api/connect/install":
                    with self.server.connecting:
                        return self._json(200, connect.install())
                if url.path in ("/api/connect", "/api/disconnect"):
                    with self.server.connecting:  # not the session's lock: starting the agent's program takes seconds
                        return self._json(200, connect.disconnect() if url.path == "/api/disconnect"
                                          else connect.connect(body.get("agent"), body.get("real_names") is True))
                if url.path in ("/api/reports/rename", "/api/reports/delete"):
                    with kept.LOCK:
                        if url.path == "/api/reports/rename":
                            kept.rename(body.get("id"), body.get("name"))
                        else:
                            kept.delete(body.get("id"))
                        now = kept_reports()
                    if url.path == "/api/reports/delete":
                        session.drop(body["id"])  # takes the session's lock, so not inside this one
                    return self._json(200, now)
                if url.path in ("/api/compare", "/api/compare/made"):
                    with kept.LOCK:
                        if url.path == "/api/compare/made":
                            compare.mark(body.get("before"), body.get("finding"), body.get("made"))
                        return self._json(200, compare.compare(body.get("before"), body.get("after"), body.get("workflow")))
                if url.path.startswith("/api/llm/"):  # not the session's lock: an LLM can take minutes
                    return self._llm(url.path.removeprefix("/api/llm/"), body)
                with session.lock:
                    if url.path == "/api/reset":
                        session.clear_raw()
                        return self._json(200, {"ok": True})
                    if url.path == "/api/prepare":
                        if body.get("given") is True:
                            session.add_given()
                        return self._json(200, session.prepare(body.get("keep_names") is True,
                                                               body.get("llm_inputs") is True))
                    if url.path == "/api/submit":
                        return self._json(200, session.submit(str(body.get("token", "")), _prices(body), body.get("tools")))
                    if url.path == "/api/tools":
                        return self._json(200, session.listed(str(body.get("text", ""))))
            if route == ("GET", "/api/status"):
                with session.lock:
                    return self._json(200, session.status())
            return self._send(404, b"not found")
        except (ValueError, TypeError, PrepareError, RemoteError, llm.LlmError, OSError) as exc:
            self.close_connection = True  # a refused upload may leave its body unread
            return self._json(400, {"error": str(exc)})

    def _kept(self, path: str, report: str) -> None:
        """A report from My reports: its page, or its JSON as it came from Openly7."""
        with kept.LOCK:
            try:
                if path == "/report":
                    return self._send(200, kept_report(report).encode(), "text/html; charset=utf-8")
                return self._send(200, kept.read(report), "application/json",
                                  {"Content-Disposition": 'attachment; filename="report.json"'})
            except ValueError as exc:
                return self._send(404, str(exc).encode())

    def _llm(self, action: str, body: dict) -> None:
        """The Analyze page's chat with the user's own LLM (see analyze.py)."""
        chat = self.server.analyze
        if action == "connect":
            return self._json(200, chat.connect(body.get("llm"), body.get("fields")))
        if action == "models":
            return self._json(200, {"models": llm.models(body.get("llm"), body.get("fields"))})
        if action in ("disconnect", "clear"):
            return self._json(200, getattr(chat, action)())
        if action in ("seal", "ask"):
            return self._json(200, getattr(chat, action)(body.get("text")))
        if action == "decide":
            return self._json(200, chat.decide(body.get("report"), body.get("finding"), body.get("choice"), body.get("note")))
        if action == "task":
            return self._json(200, chat.task(body.get("report")))
        if action == "folders":
            return self._json(200, run_task.folders(body.get("folder")))
        if action == "approve":
            return self._json(200, {"auto": chat.approve(body.get("report"), body.get("folder"))})
        if action == "auto":
            return self._json(200, {"auto": chat.auto.shown()})
        if action == "auto_stop":
            return self._json(200, {"auto": chat.auto.stop()})
        if action in ("keep", "discard"):
            return self._json(200, getattr(chat.auto, action)(body.get("run")))
        if action == "run":
            return self._json(200, chat.run(body.get("report"), body.get("agent"), body.get("folder")))
        return self._send(404, b"not found")

    def _discard_body(self) -> None:
        """Read and drop a refused request's body, if it is small, so the refusal reaches the sender."""
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return
        if 0 < length <= MAX_DISCARD_BYTES:
            self.rfile.read(length)

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if not 0 <= length <= MAX_JSON_BYTES:
            raise ValueError("request too large")
        data = json.loads(self.rfile.read(length) or b"{}")
        if not isinstance(data, dict):
            raise TypeError("send a JSON object")
        return data

    do_GET = do_PUT = do_POST = _route


def _prices(body: dict) -> list[float] | None:
    prices = body.get("prices")
    if prices is None:
        return None
    if not (isinstance(prices, list) and len(prices) == 2
            and all(isinstance(p, (int, float)) and not isinstance(p, bool) and 0 <= p <= 1e6 for p in prices)):
        raise ValueError("give both prices in $ per 1M tokens, or neither")
    return [float(p) for p in prices]


def _stop(signum, frame):
    raise KeyboardInterrupt  # so a plain kill also deletes the copied files


# CTRL_CLOSE_EVENT, CTRL_LOGOFF_EVENT, CTRL_SHUTDOWN_EVENT (the last two probably never arrive; see below)
CONSOLE_CLOSE_EVENTS = (2, 5, 6)


def delete_on_console_close(workdir: Path):
    """Windows: delete ``workdir`` when the console window is closed.

    Windows ends the process as soon as the console handlers return for a
    close, before Python's signal handlers and ``finally`` blocks run, so the
    files are deleted in the handler itself. Ctrl-C and Ctrl-Break are passed
    on to Python, whose cleanup in ``serve`` deletes them. Sign-out and
    shutdown are handled the same way if they arrive, but they are probably
    not delivered once the browser has been opened: Windows doesn't send them
    to a console program that has loaded user32.dll (#58). The caller keeps
    the returned handler alive.
    """
    import ctypes
    from ctypes import wintypes

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)
    def handler(event):
        if event in CONSOLE_CLOSE_EVENTS:
            shutil.rmtree(workdir, ignore_errors=True)
        return False

    if not ctypes.windll.kernel32.SetConsoleCtrlHandler(handler, True):
        raise ctypes.WinError()
    return handler


def _blocked(exc: OSError) -> ValueError | None:
    """What to say when this program may not write its working folder or open its page's port: a coding agent's
    sandbox refuses both, with nothing but "Operation not permitted". None for any other error."""
    if not (isinstance(exc, PermissionError) or exc.errno in (errno.ENOENT, errno.EROFS)):
        return None
    return ValueError(f"profiler-client app was not allowed to start its page on this computer ({exc.strerror}). If a "
                      "coding agent ran it, the agent's sandbox blocks this: approve running the same command outside "
                      "the sandbox, or run it yourself in a terminal. Nothing was sent")


def serve(server: str, port: int = 0, open_browser: bool = True, prices: token_prices.Prices | None = None,
          files: list[str] | None = None) -> None:
    origin = server_origin(server)
    given = given_files(files or [])
    signal.signal(signal.SIGTERM, _stop)
    if hasattr(signal, "SIGBREAK"):  # Windows: Ctrl-Break
        signal.signal(signal.SIGBREAK, _stop)
    try:
        workdirs.sweep()  # folders left by an app that was killed
        workdir = workdirs.make()  # mode 0700
    except OSError as exc:
        raise _blocked(exc) or exc from None
    _on_close = delete_on_console_close(workdir) if os.name == "nt" else None  # kept alive while serving
    try:
        try:
            httpd = AppServer(port, Session(workdir, origin, prices, given))
        except OSError as exc:
            raise _blocked(exc) or exc from None
        print(f"profiler-client app, sending to {origin}\n\n  {httpd.url}\n\n"
              "Open that address in your browser. Ctrl-C stops the app and deletes the files it copied.", flush=True)
        if open_browser:
            webbrowser.open(httpd.url)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            httpd.analyze.auto.close()
            httpd.server_close()
    finally:
        shutil.rmtree(workdir, ignore_errors=True)

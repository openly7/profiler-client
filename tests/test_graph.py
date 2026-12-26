"""The workflow graph is drawn from parent -> event_id links only."""
from profiler_client.contract import TraceEvent
from profiler_client.graph import build_graph


def _ev(run, eid, node, parent=None, cost=0.0, workflow="wf"):
    return TraceEvent(trace_id="t", run_id=run, workflow=workflow, agent="a", event_type="tool_call",
                      node=node, event_id=eid, parent=parent, cost=cost)


def test_a_branch_gives_the_expected_counts():
    # run 1: llm chose A and B; run 2: llm chose A; a step in another workflow is ignored
    events = [
        _ev("r1", "e1", "llm", cost=1.0), _ev("r1", "e2", "A", "e1"), _ev("r1", "e3", "B", "e1"),
        _ev("r2", "e4", "llm", cost=2.0), _ev("r2", "e5", "A", "e4"),
        _ev("r3", "x1", "other", "e1", workflow="wf2"),
    ]
    out = build_graph(events, "wf", "invokes")
    assert out["availability"] == {"available": True}
    graph = out["graph"]
    assert graph["relation"] == "invokes" and graph["run_count"] == 2
    assert {n["id"]: (n["occurrences"], n["cost"]) for n in graph["nodes"]} == {
        "llm": (2, 3.0), "A": (2, 0.0), "B": (1, 0.0)}
    edges = {(e["from"], e["to"]): e for e in graph["edges"]}
    assert set(edges) == {("llm", "A"), ("llm", "B")}
    assert edges[("llm", "A")]["transition_count"] == 2 and edges[("llm", "A")]["distinct_run_count"] == 2
    assert edges[("llm", "A")]["evidence_sample"] == [{"run_id": "r1", "event_id": "e2"},
                                                     {"run_id": "r2", "event_id": "e5"}]


def test_event_order_alone_draws_no_edge():
    # three steps in a row, no parents: order is not evidence of a link
    events = [_ev("r1", f"e{i}", n) for i, n in enumerate("ABC")]
    assert build_graph(events, "wf", "invokes")["availability"] == {"available": False, "code": "NO_PARENT_LINKS"}


def test_a_parent_taken_from_step_order_is_a_follows_link_unless_a_recorded_one_shares_it():
    def ordered(run, eid, node, parent):
        return _ev(run, eid, node, parent).model_copy(update={"parent_by": "order"})
    events = [_ev("r1", "l1", "llm", cost=1.0), ordered("r1", "t1", "A", "l1"), ordered("r1", "t2", "B", "l1"),
              _ev("r2", "l2", "llm", cost=1.0), _ev("r2", "t3", "B", "l2")]
    kinds = {(e["from"], e["to"]): e["kind"] for e in build_graph(events, "wf", "invokes")["graph"]["edges"]}
    assert kinds == {("llm", "A"): "follows", ("llm", "B"): "invokes"}


def test_contract_v1_data_has_no_graph():
    events = [_ev("r1", None, "llm"), _ev("r1", None, "A", "m1")]
    assert build_graph(events, "wf", None) == {"availability": {"available": False, "code": "NO_EVENT_IDS"}}


def test_what_an_llm_call_read_and_whether_it_replied_close_the_loop():
    def llm(run, eid, trigger, parent=None):
        return TraceEvent(trace_id="t", run_id=run, workflow="wf", agent="a", event_type="decision",
                          node=f"llm_call ← {trigger.removesuffix(' (error)')}", event_id=eid, parent=parent, model="m",
                          trigger=trigger, cost=1.0)
    # prompt -> llm chooses A -> llm reads A's result, chooses A again -> llm reads it, replies
    events = [
        llm("r1", "l1", "user_prompt"), _ev("r1", "t1", "A", "l1"),
        llm("r1", "l2", "A"), _ev("r1", "t2", "A", "l2"),
        llm("r1", "l3", "A (error)"),
    ]
    graph = build_graph(events, "wf", "invokes")["graph"]
    edges = {(e["from"], e["to"]): (e["kind"], e["transition_count"]) for e in graph["edges"]}
    assert edges == {
        ("@prompt", "llm_call ← user_prompt"): ("starts", 1),
        ("llm_call ← user_prompt", "A"): ("invokes", 1),
        ("A", "llm_call ← A"): ("reads_result", 2),
        ("llm_call ← A", "A"): ("invokes", 1),
        ("llm_call ← A", "@reply"): ("ends", 1),
    }
    # with links of unknown meaning, no run is said to end in a reply
    unspecified = build_graph(events, "wf", "unspecified")["graph"]
    assert all(e["kind"] != "ends" for e in unspecified["edges"])


def _agent_ev(run, eid, agent, node, parent=None):
    return TraceEvent(trace_id="t", run_id=run, workflow="wf", agent=agent, event_type="tool_call",
                      node=node, event_id=eid, parent=parent)


def test_each_agent_gets_its_own_box_and_handoffs_say_fork_branch_or_loop():
    # r1, r2: the router starts fraud and credit together (both look up the balance), then letter
    # r3: the router starts docs alone, docs hands back to kyc, which ran before (a loop), then letter
    events = []
    for run in ("r1", "r2"):
        events += [_agent_ev(run, f"{run}k", "kyc", "kyc_lookup"), _agent_ev(run, f"{run}r", "sup", "route"),
                   _agent_ev(run, f"{run}f", "fraud", "balance", f"{run}r"),
                   _agent_ev(run, f"{run}c", "credit", "balance", f"{run}r"),
                   _agent_ev(run, f"{run}s", "credit", "score", f"{run}c")]
    events += [_agent_ev("r3", "k1", "kyc", "kyc_lookup"), _agent_ev("r3", "r", "sup", "route"),
               _agent_ev("r3", "d", "docs", "validate", "r"), _agent_ev("r3", "k2", "kyc", "kyc_lookup", "d")]
    graph = build_graph(events, "wf", "invokes")["graph"]
    assert graph["version"] == 4
    nodes = {n["id"]: n for n in graph["nodes"]}
    # the balance lookup is one box per agent; a step only one agent uses keeps its name
    assert nodes["balance @ fraud"]["agent"] == "fraud" and nodes["balance @ fraud"]["step"] == "balance"
    assert nodes["balance @ credit"]["occurrences"] == 2 and "step" not in nodes["score"]
    edges = {(e["from"], e["to"]): e for e in graph["edges"]}
    assert edges[("balance @ credit", "score")].keys().isdisjoint({"fork", "loop"})  # within one agent
    assert edges[("route", "balance @ fraud")]["fork"] == {"mode": "both", "share_of_runs": 0.667}
    assert edges[("route", "balance @ credit")]["fork"] == {"mode": "both", "share_of_runs": 0.667}
    assert edges[("route", "validate")]["fork"] == {"mode": "either", "share_of_runs": 0.333}
    assert edges[("validate", "kyc_lookup")]["loop"] == {"runs": 1, "share_of_runs": 0.333, "passes": 1.0}
    assert "loop" not in edges[("route", "validate")]  # docs had not run before


def _decision(run, eid, node, trigger, cost=1.0):
    return TraceEvent(trace_id="t", run_id=run, workflow="wf", agent="sup", event_type="decision", node=node,
                      event_id=eid, model="m", trigger=trigger, cost=cost)


def test_the_agent_graph_has_one_link_per_agent_pair_and_ranks_from_the_start():
    # kyc looks up; the router hands to fraud and credit together, or (r3) to docs, which hands back to kyc;
    # after the checks the router reads both results and hands to the letter
    events = []
    for run in ("r1", "r2", "r3"):
        events += [_agent_ev(run, f"{run}k", "kyc", "kyc_lookup"), _decision(run, f"{run}d1", "route_kyc", "kyc_lookup")]
        if run == "r3":
            events += [_agent_ev(run, f"{run}v", "docs", "validate", f"{run}d1"),
                       _agent_ev(run, f"{run}k2", "kyc", "kyc_lookup", f"{run}v"),
                       _decision(run, f"{run}d1b", "route_kyc", "kyc_lookup")]
            d = f"{run}d1b"
        else:
            d = f"{run}d1"
        events += [_agent_ev(run, f"{run}f", "fraud", "balance", d), _agent_ev(run, f"{run}r", "fraud", "risk", d),
                   _agent_ev(run, f"{run}c", "credit", "balance", d), _agent_ev(run, f"{run}s", "credit", "score", d),
                   _decision(run, f"{run}d2", "route_checks", "risk + score", cost=3.0),
                   _agent_ev(run, f"{run}l", "letter", "send", f"{run}d2")]
    ag = build_graph(events, "wf", "invokes")["graph"]["agent_graph"]
    assert ag["router"] == "sup"
    agents = {a["id"]: a for a in ag["agents"]}
    assert [a["id"] for a in ag["agents"]][:2] == ["sup", "kyc"]  # the router first, then run order
    assert {a: x["rank"] for a, x in agents.items()} == {
        "sup": None, "kyc": 0, "docs": 1, "fraud": 1, "credit": 1, "letter": 2}
    assert agents["fraud"]["alongside"] == ["credit"] and agents["docs"]["alongside"] == []
    assert agents["sup"]["share"] == 1.0 and agents["kyc"]["runs"] == 3 and agents["fraud"]["steps"] == 2
    assert {d["id"]: (d["calls"], d["cost"], d["share"]) for d in ag["decisions"]} == {
        "route_kyc": (4, 4.0, 0.308), "route_checks": (3, 9.0, 0.692)}
    links = {(x["kind"], x.get("from_agent") or x.get("decision"), x.get("to_agent") or x.get("decision")): x
             for x in ag["links"]}
    # one link per pair, and never to a single tool
    assert set(links) == {
        ("reads", "kyc", "route_kyc"), ("reads", "fraud", "route_checks"), ("reads", "credit", "route_checks"),
        ("handoff", "route_kyc", "fraud"), ("handoff", "route_kyc", "credit"), ("handoff", "route_kyc", "docs"),
        ("handoff", "route_checks", "letter"), ("direct", "docs", "kyc")}
    assert (links[("handoff", "route_kyc", "fraud")]["mode"], links[("handoff", "route_kyc", "fraud")]["share"]) == (
        "both", 1.0)
    assert links[("handoff", "route_kyc", "docs")]["mode"] == "either"
    assert links[("direct", "docs", "kyc")]["mode"] == "return"
    # kyc's repeated pass is one free lookup: it costs nothing, and that is a known amount
    assert links[("direct", "docs", "kyc")]["loop"] == {"runs": 1, "share_of_runs": 0.333, "passes": 1.0,
                                                        "cost": 0.0, "cost_per_run": 0.0, "share_of_cost": 0.0}


def test_a_pipeline_with_no_llm_handoffs_has_no_router_and_ranks_in_order():
    events = []
    for run in ("r1", "r2"):
        events += [_agent_ev(run, f"{run}a", "intake", "read"), _agent_ev(run, f"{run}b", "check", "verify", f"{run}a"),
                   _agent_ev(run, f"{run}c", "reply", "send", f"{run}b")]
    ag = build_graph(events, "wf", "invokes")["graph"]["agent_graph"]
    assert ag["router"] is None and ag["decisions"] == []
    assert [(a["id"], a["rank"]) for a in ag["agents"]] == [("intake", 0), ("check", 1), ("reply", 2)]
    assert {x["mode"] for x in ag["links"]} == {"either"} and {x["kind"] for x in ag["links"]} == {"direct"}


def _handed_over(with_router):
    # r1: the worker looks up, then its LLM call reads the result. r2: the same, both started by the
    # router's call "x", which is dropped when with_router is False (a parent no event has)
    def llm(run, eid, parent):
        return TraceEvent(trace_id="t", run_id=run, workflow="wf", agent="worker", event_type="decision",
                          node="llm_call ← lookup", event_id=eid, parent=parent, model="m", trigger="lookup")
    events = [_agent_ev("r1", "w1", "worker", "lookup"), llm("r1", "d1", "w1"),
              _agent_ev("r2", "w2", "worker", "lookup", "x"), llm("r2", "d2", "x")]
    if with_router:
        events.insert(2, _agent_ev("r2", "x", "router", "route"))
    return build_graph(events, "wf", "invokes")["graph"]


def test_a_parent_that_is_not_in_the_dataset_is_no_parent():
    graph = _handed_over(with_router=False)
    edges = {(e["from"], e["to"]): e for e in graph["edges"]}
    # r2's lookup, whose parent is missing, has no edge into it; its LLM call still reads its result
    assert set(edges) == {("lookup", "llm_call ← lookup"), ("llm_call ← lookup", "@reply")}
    assert {x["run_id"] for x in edges[("lookup", "llm_call ← lookup")]["evidence_sample"]} == {"r1", "r2"}
    assert edges[("lookup", "llm_call ← lookup")].keys().isdisjoint({"fork", "loop"})
    assert [x for x in graph["agent_graph"]["links"] if x["kind"] != "reads"] == []


def test_the_same_parent_present_draws_the_edge_and_the_handoff():
    graph = _handed_over(with_router=True)
    edges = {(e["from"], e["to"]) for e in graph["edges"]}
    assert {("route", "lookup"), ("route", "llm_call ← lookup")} <= edges
    handoffs = [x for x in graph["agent_graph"]["links"] if x["kind"] != "reads"]
    assert [(x["kind"], x["from_agent"], x["to_agent"]) for x in handoffs] == [("direct", "router", "worker")]


def _step(run, eid, agent, node, parent=None, cost=0.0, model=None):
    return TraceEvent(trace_id="t", run_id=run, workflow="wf", agent=agent,
                      event_type="decision" if model else "tool_call", node=node, event_id=eid, parent=parent,
                      cost=cost, model=model)


def _nested_loops(fix_cost=3.0):
    # r1: code, then tests, which hand back to code (fix_cost), code hands to tests again; review reads the
    # result and hands back to code (5), which hands to tests (1), and review looks again (4).
    # r2: code alone. Spend: 2 + 1 + fix_cost + 1 + 4 + 5 + 1 + 4 + 2.
    return [
        _step("r1", "c1", "code", "write", cost=2.0, model="m"),
        _step("r1", "t1", "tests", "run", "c1", cost=1.0),
        _step("r1", "c2", "code", "write", "t1", cost=fix_cost, model="m"),
        _step("r1", "t2", "tests", "run", "c2", cost=1.0),
        _step("r1", "v1", "review", "check", "t2", cost=4.0, model="m"),
        _step("r1", "c3", "code", "write", "v1", cost=5.0, model="m"),
        _step("r1", "t3", "tests", "run", "c3", cost=1.0),
        _step("r1", "v2", "review", "check", "t3", cost=4.0, model="m"),
        _step("r2", "c4", "code", "write", cost=2.0, model="m"),
    ]


def _return_links(events):
    ag = build_graph(events, "wf", "invokes")["graph"]["agent_graph"]
    return {(x.get("from_agent") or x.get("decision"), x["to_agent"]): x["loop"]
            for x in ag["links"] if x.get("mode") == "return"}


def test_a_loop_costs_its_repeated_passes_and_nested_loops_count_each_step_once():
    loops = _return_links(_nested_loops())
    assert set(loops) == {("tests", "code"), ("write", "tests"), ("check", "code")}
    cost = {k: (v["cost"], v["cost_per_run"], v["share_of_cost"]) for k, v in loops.items()}
    # the first pass into each agent is never counted; t3 is the tests' repeat, not part of review's loop
    assert cost == {("tests", "code"): (3.0, 3.0, 0.13), ("write", "tests"): (2.0, 2.0, 0.087),
                    ("check", "code"): (5.0, 5.0, 0.217)}
    assert sum(v["cost"] for v in loops.values()) <= 23.0


def test_a_loop_with_an_unpriced_model_call_shows_no_amount():
    loops = _return_links(_nested_loops(fix_cost=0.0))
    assert {k for k, v in loops.items() if v["cost"] is None} == {("tests", "code")}
    assert loops[("tests", "code")]["cost_per_run"] is None and loops[("tests", "code")]["share_of_cost"] is None
    assert loops[("check", "code")]["cost"] == 5.0  # its own repeat is priced


def test_a_loop_shows_no_amount_when_nothing_in_the_workflow_has_a_cost():
    free = [e.model_copy(update={"cost": 0.0, "model": None}) for e in _nested_loops()]
    assert all(v["cost"] is None for v in _return_links(free).values())

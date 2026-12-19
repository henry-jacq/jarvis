"""The REST routes and client methods added for the MCP tools, end to end in-process."""

from jarvis.engine.models.security import AuditEvent
from jarvis.engine.models.worker import WorkerProcess
from jarvis.engine.schemas.agent import AgentCreate, AgentVersionCreate
from jarvis.engine.schemas.conversation import ConversationCreate, MessageCreate
from jarvis.engine.schemas.job import JobCreate
from jarvis.engine.schemas.memory import MemoryCandidateCreate
from jarvis.engine.schemas.project import ProjectCreate
from jarvis.engine.schemas.schedule import ScheduleCreate
from jarvis.engine.schemas.workflow import (
    WorkflowAgentBindingCreate,
    WorkflowCreate,
    WorkflowEdgeCreate,
    WorkflowNodeCreate,
    WorkflowVersionCreate,
)

AGENT = AgentCreate(
    name="Route Agent",
    role="Tester",
    initial_version=AgentVersionCreate(system_prompt="Be brief.", model_provider="mock", model_name="mock-model"),
)


def test_agents_executions_and_workflow_graph(service_client) -> None:
    client, _ = service_client
    agent = client.create_agent(AGENT)
    assert client.active_agent_version(agent.id).system_prompt == "Be brief."

    run = client.run_task("Say hi", agent_id=agent.id)
    assert run.parent_execution_id is None
    assert [e.id for e in client.list_executions(status="COMPLETED", type=run.type, limit=5)] == [run.id]
    assert client.list_executions(status="FAILED") == []
    assert client.list_executions(limit=0) == []

    wf = client.create_workflow(WorkflowCreate(
        name="Pipeline",
        initial_version=WorkflowVersionCreate(
            nodes=[WorkflowNodeCreate(node_key="a", agent_id=agent.id), WorkflowNodeCreate(node_key="b", agent_id=agent.id)],
            edges=[WorkflowEdgeCreate(source_node_key="a", target_node_key="b")],
            agent_bindings=[WorkflowAgentBindingCreate(agent_id=agent.id, role="worker")],
        ),
    ))
    graph = client.workflow_graph(wf.id)
    assert graph.workflow.name == "Pipeline" and graph.version == 1
    assert [n.node_key for n in graph.nodes] == ["a", "b"]
    assert [(e.source_node_key, e.target_node_key) for e in graph.edges] == [("a", "b")]
    assert graph.agent_bindings[0].role == "worker"


def test_conversations_schedules_and_jobs(service_client) -> None:
    client, _ = service_client
    agent = client.create_agent(AGENT)
    project = client.create_project(ProjectCreate(name="Site"))
    conv = client.create_conversation(ConversationCreate(
        title="Plan", project_id=project.id, initial_message=MessageCreate(role="user", content="Hello")
    ))
    assert [c.id for c in client.list_conversations(project_id=project.id, limit=5)] == [conv.id]
    assert [c.id for c in client.project_conversations(project.id)] == [conv.id]
    assert client.conversation_messages(conv.id)[0].content == "Hello"

    sched = client.create_schedule(ScheduleCreate(
        name="Daily", agent_id=agent.id, schedule_expression="interval:3600", task_input={"task": "check"}
    ))
    assert client.get_schedule(sched.id).name == "Daily"

    job = client.submit_job(JobCreate(task="Later", agent_id=agent.id))
    assert [j.id for j in client.list_jobs(status=job.status, limit=1)] == [job.id]
    assert client.list_jobs(status="FAILED") == []


def test_memory_workers_and_audit_filters(service_client) -> None:
    client, factory = service_client
    client.propose_memory(MemoryCandidateCreate(scope="global", key="db", content="Uses SQLite", importance=0.4))
    client.propose_memory(MemoryCandidateCreate(scope="global", key="tz", content="IST", importance=0.9))
    assert len(client.memory_context(scopes=["global"])["global"]) == 2
    assert [m["key"] for m in client.memory_context(scopes=["global"], min_importance=0.5)["global"]] == ["tz"]
    assert isinstance(client.search_memory("SQLite", scopes=["global"]), list)
    updated, evicted = client.decay_memory(0.5)
    assert updated + evicted == 2

    with factory() as db:
        db.add(WorkerProcess(worker_id="w-1", pid=4242, status="RUNNING"))
        db.add_all([
            AuditEvent(action="tool_executed", tool_name="git_diff", agent_id="a1", decision="ALLOW"),
            AuditEvent(action="tool_executed", tool_name="shell", agent_id="a2", decision="DENY"),
        ])
        db.commit()
    assert [(w.worker_id, w.pid) for w in client.list_workers()] == [("w-1", 4242)]
    assert [e["tool_name"] for e in client.audit_events(agent_id="a1")] == ["git_diff"]
    assert [e["agent_id"] for e in client.audit_events(tool_name="shell")] == ["a2"]

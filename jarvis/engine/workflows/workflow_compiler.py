from typing import Any, Dict, List, Optional

from jarvis.kernel.config import settings
from jarvis.engine.workflows.safe_eval import UnsafeExpressionError, validate_expression

VALID_NODE_TYPES = {"agent", "tool", "condition", "human_approval"}


class WorkflowCompiler:
    """
    Validates developer-defined workflows and compiles them for execution.
    Accepts ORM nodes/edges or their Pydantic create-schemas (same attribute names),
    so the same checks run at publish time and at execution time.
    """

    def validate_graph(self, nodes: List[Any], edges: List[Any], max_nodes: Optional[int] = None) -> Dict[str, Any]:
        max_nodes = max_nodes if max_nodes is not None else settings.MAX_NODES

        if not nodes:
            raise ValueError("Workflow graph contains no nodes.")
        if len(nodes) > max_nodes:
            raise ValueError(f"Workflow exceeds maximum allowed node count ({len(nodes)} > {max_nodes}).")

        node_keys = set()
        for n in nodes:
            if n.node_key in node_keys:
                raise ValueError(f"Duplicate node key '{n.node_key}'.")
            if n.node_key == "END":
                raise ValueError("'END' is reserved and cannot be used as a node key.")
            node_keys.add(n.node_key)
            if n.node_type and n.node_type not in VALID_NODE_TYPES:
                raise ValueError(f"Node '{n.node_key}' has unknown type '{n.node_type}'. "
                                 f"Valid types: {sorted(VALID_NODE_TYPES)}.")

        unconditional_sources = set()
        for edge in edges:
            if edge.source_node_key not in node_keys:
                raise ValueError(f"Edge source node '{edge.source_node_key}' does not exist in graph.")
            if edge.target_node_key not in node_keys and edge.target_node_key != "END":
                raise ValueError(f"Edge target node '{edge.target_node_key}' does not exist in graph.")
            if edge.condition_expression:
                try:
                    validate_expression(edge.condition_expression)
                except UnsafeExpressionError as e:
                    raise ValueError(
                        f"Edge {edge.source_node_key} -> {edge.target_node_key} has an invalid condition: {e}"
                    ) from e
            else:
                if edge.source_node_key in unconditional_sources:
                    raise ValueError(
                        f"Node '{edge.source_node_key}' has more than one unconditional outgoing edge; "
                        f"routing would be ambiguous."
                    )
                unconditional_sources.add(edge.source_node_key)

        # Entry node: the unique node with no incoming edges (or the first node if every node has one).
        incoming_targets = {e.target_node_key for e in edges}
        entry_nodes = [n for n in nodes if n.node_key not in incoming_targets]
        if len(entry_nodes) > 1:
            raise ValueError(
                f"Workflow has multiple entry nodes {[n.node_key for n in entry_nodes]}; "
                f"exactly one node may have no incoming edges."
            )
        entry_node_key = entry_nodes[0].node_key if entry_nodes else nodes[0].node_key

        return {
            "valid": True,
            "entry_node_key": entry_node_key,
            "node_count": len(nodes),
            "edge_count": len(edges)
        }

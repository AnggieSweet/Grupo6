"""GraphRAG Engine built on NetworkX for multi-hop supply-chain dependency & impact analysis."""

from __future__ import annotations

import re
from typing import Any
import unicodedata

import networkx as nx

from app.models import GraphTraversalTrace


class SupplyChainGraphRAG:
    """Multi-hop Knowledge Graph modeling Suppliers -> Components -> SKUs -> Warehouses -> Orders -> Clients."""

    def __init__(self) -> None:
        self.graph = nx.DiGraph()
        self._load_knowledge_graph()

    def _load_knowledge_graph(self) -> None:
        nodes = [
            ("SUP-ANDES-CHIP", {"type": "Proveedor", "name": "Andes Microelectronics S.A.", "country": "Taiwan/Chile", "status": "RETRASO_ADUANA_72H"}),
            ("SUP-PACIFIC-BAT", {"type": "Proveedor", "name": "Pacific Lithium Cells", "country": "Corea del Sur", "status": "OPERATIVO"}),
            ("COMP-MCU-X9", {"type": "Componente", "name": "Controlador Neural MCU-X9", "criticality": "ALTA"}),
            ("COMP-LITH-5000", {"type": "Componente", "name": "Batería Industrial 5000mAh", "criticality": "MEDIA"}),
            ("SKU-LAPTOP-PRO15", {"type": "Producto_SKU", "name": "Workstation OmniBook Pro 15", "unit_price_usd": 1450.0}),
            ("SKU-POS-TERM2", {"type": "Producto_SKU", "name": "Terminal Biométrico POS-Term2", "unit_price_usd": 620.0}),
            ("SKU-MOUSE-ERG", {"type": "Producto_SKU", "name": "Mouse Ergonómico Pro", "unit_price_usd": 85.0}),
            ("CD-SANTIAGO-NORTE", {"type": "Centro_Distribucion", "name": "CD Quilicura Norte", "region": "RM", "capacity_status": "QUIEBRE_PARCIAL"}),
            ("CD-VALPARAISO", {"type": "Centro_Distribucion", "name": "CD Puerto Valparaíso", "region": "Valparaíso", "capacity_status": "STOCK_DISPONIBLE"}),
            ("CD-CONCEPCION", {"type": "Centro_Distribucion", "name": "CD Biobío Sur", "region": "Biobío", "capacity_status": "STOCK_DISPONIBLE"}),
            ("CARRIER-ANDINO", {"type": "Transportista", "name": "Logística Andino Express", "sla_tier": "AIR_24H"}),
            ("ORD-9041", {"type": "Orden_Pedido", "name": "Orden Enterprise ORD-9041", "amount_usd": 2900.0, "status": "DELAYED_36H"}),
            ("ORD-9088", {"type": "Orden_Pedido", "name": "Orden Clínica ORD-9088", "amount_usd": 1860.0, "status": "AT_RISK"}),
            ("ORD-9105", {"type": "Orden_Pedido", "name": "Orden Retail ORD-9105", "amount_usd": 170.0, "status": "DELIVERED_DEFECTIVE"}),
            ("CLI-MINERA-ATACAMA", {"type": "Cliente_Enterprise", "name": "Minera Atacama Corp", "tier": "Platinum_B2B", "sla_hours": 24}),
            ("CLI-CLINICA-SUR", {"type": "Cliente_Enterprise", "name": "Red Clínica del Sur", "tier": "Gold_B2B", "sla_hours": 24}),
            ("CLI-ANA-TORRES", {"type": "Cliente_Retail", "name": "Ana Torres", "tier": "Standard_B2C", "sla_hours": 72}),
        ]
        for node_id, attrs in nodes:
            self.graph.add_node(node_id, **attrs)

        edges = [
            ("SUP-ANDES-CHIP", "COMP-MCU-X9", "SUMINISTRA_COMPONENTE"),
            ("SUP-PACIFIC-BAT", "COMP-LITH-5000", "SUMINISTRA_COMPONENTE"),
            ("COMP-MCU-X9", "SKU-LAPTOP-PRO15", "INTEGRA_EN_PRODUCTO"),
            ("COMP-MCU-X9", "SKU-POS-TERM2", "INTEGRA_EN_PRODUCTO"),
            ("COMP-LITH-5000", "SKU-LAPTOP-PRO15", "INTEGRA_EN_PRODUCTO"),
            ("SKU-LAPTOP-PRO15", "CD-SANTIAGO-NORTE", "ALMACENADO_EN_PRIMARIO"),
            ("SKU-LAPTOP-PRO15", "CD-VALPARAISO", "STOCK_RESPALDO_EN"),
            ("SKU-POS-TERM2", "CD-SANTIAGO-NORTE", "ALMACENADO_EN_PRIMARIO"),
            ("SKU-POS-TERM2", "CD-CONCEPCION", "STOCK_RESPALDO_EN"),
            ("CD-SANTIAGO-NORTE", "ORD-9041", "DESPACHA_ORDEN"),
            ("CD-SANTIAGO-NORTE", "ORD-9088", "DESPACHA_ORDEN"),
            ("CD-VALPARAISO", "CARRIER-ANDINO", "CONECTA_TRANSPORTE_EXPRESS"),
            ("ORD-9041", "CLI-MINERA-ATACAMA", "PERTENECE_A_CLIENTE"),
            ("ORD-9088", "CLI-CLINICA-SUR", "PERTENECE_A_CLIENTE"),
            ("SKU-MOUSE-ERG", "ORD-9105", "INCLUIDO_EN_ORDEN"),
            ("ORD-9105", "CLI-ANA-TORRES", "PERTENECE_A_CLIENTE"),
        ]
        for src, dst, rel in edges:
            self.graph.add_edge(src, dst, relation=rel)

    KEYWORD_ALIASES: dict[str, str] = {
        "ANDES": "SUP-ANDES-CHIP",
        "MICROELECTRONICS": "SUP-ANDES-CHIP",
        "PACIFIC": "SUP-PACIFIC-BAT",
        "LITHIUM": "SUP-PACIFIC-BAT",
        "MCU": "COMP-MCU-X9",
        "CHIP": "COMP-MCU-X9",
        "CHIPS": "COMP-MCU-X9",
        "CONTROLADOR": "COMP-MCU-X9",
        "BATERIA": "COMP-LITH-5000",
        "BATERIAS": "COMP-LITH-5000",
        "OMNIBOOK": "SKU-LAPTOP-PRO15",
        "LAPTOP": "SKU-LAPTOP-PRO15",
        "LAPTOPS": "SKU-LAPTOP-PRO15",
        "NOTEBOOK": "SKU-LAPTOP-PRO15",
        "NOTEBOOKS": "SKU-LAPTOP-PRO15",
        "WORKSTATION": "SKU-LAPTOP-PRO15",
        "TERMINAL": "SKU-POS-TERM2",
        "TERMINALES": "SKU-POS-TERM2",
        "BIOMETRICO": "SKU-POS-TERM2",
        "BIOMETRICOS": "SKU-POS-TERM2",
        "POS": "SKU-POS-TERM2",
        "MOUSE": "SKU-MOUSE-ERG",
        "QUILICURA": "CD-SANTIAGO-NORTE",
        "SANTIAGO NORTE": "CD-SANTIAGO-NORTE",
        "VALPARAISO": "CD-VALPARAISO",
        "CONCEPCION": "CD-CONCEPCION",
        "BIOBIO": "CD-CONCEPCION",
        "ANDINO": "CARRIER-ANDINO",
        "TRANSPORTISTA": "CARRIER-ANDINO",
        "MINERA": "CLI-MINERA-ATACAMA",
        "ATACAMA": "CLI-MINERA-ATACAMA",
        "CLINICA": "CLI-CLINICA-SUR",
        "ANA TORRES": "CLI-ANA-TORRES",
        "9041": "ORD-9041",
        "9088": "ORD-9088",
        "9105": "ORD-9105",
    }

    @staticmethod
    def _normalize(text: str) -> str:
        decomposed = unicodedata.normalize("NFKD", text)
        return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).upper()

    def catalog(self) -> list[str]:
        """Compact node catalog (id: type - name) given to the LLM so it maps paraphrases to real node IDs."""
        return [f"{nid}: {d.get('type')} - {d.get('name')}" for nid, d in self.graph.nodes(data=True)]

    def detect_entities(self, query: str) -> list[str]:
        """Match node IDs, node names and normalized aliases (word boundaries, accent-insensitive).
        Returns [] when nothing matches: the agent never assumes a default seed."""
        q_norm = self._normalize(query)
        matched: list[str] = []
        for node_id, data in self.graph.nodes(data=True):
            if node_id in q_norm or self._normalize(str(data.get("name", ""))) in q_norm:
                matched.append(node_id)
        for kw, nid in self.KEYWORD_ALIASES.items():
            if re.search(rf"(?<![A-Z0-9]){re.escape(kw)}(?![A-Z0-9])", q_norm) and nid not in matched:
                matched.append(nid)
        return matched

    def _format_chain(self, path: list[str]) -> str:
        parts = [path[0]]
        for u, v in zip(path, path[1:]):
            parts.append(f"--{self.graph.edges[u, v].get('relation')}--> {v}")
        return " ".join(parts)

    def _paths_through(self, seed: str, max_hops: int) -> list[list[str]]:
        """All directed chains root -> ... -> seed -> ... -> leaf (bounded): the retrieved evidence paths."""
        g = self.graph
        roots = [a for a in nx.ancestors(g, seed) if g.in_degree(a) == 0]
        leaves = [d for d in nx.descendants(g, seed) if g.out_degree(d) == 0]
        ups: list[list[str]] = []
        for r in roots:
            ups.extend(nx.all_simple_paths(g, r, seed, cutoff=max_hops))
        downs: list[list[str]] = []
        for leaf in leaves:
            downs.extend(nx.all_simple_paths(g, seed, leaf, cutoff=max_hops))
        chains = [up + down[1:] for up in (ups or [[seed]]) for down in (downs or [[seed]])]
        chains.sort(key=lambda c: (-len(c), c))
        return chains[:14]

    def query_multi_hop(
        self, query: str, seed_ids: list[str] | None = None, max_hops: int = 5
    ) -> GraphTraversalTrace:
        """Retrieve every relation chain that passes through the detected entities and summarize the impact."""
        seeds = [s for s in (seed_ids or []) if s in self.graph]
        for nid in self.detect_entities(query):
            if nid not in seeds:
                seeds.append(nid)

        visited_nodes: list[str] = []
        relationships_path: list[str] = []
        reasoning_paths: list[str] = []
        for seed in seeds:
            for chain in self._paths_through(seed, max_hops):
                chain_str = self._format_chain(chain)
                if chain_str not in reasoning_paths:
                    reasoning_paths.append(chain_str)
                for n in chain:
                    if n not in visited_nodes:
                        visited_nodes.append(n)
                for u, v in zip(chain, chain[1:]):
                    step = (
                        f"[{u} ({self.graph.nodes[u].get('type')})] --({self.graph.edges[u, v].get('relation')})--> "
                        f"[{v} ({self.graph.nodes[v].get('type')})]"
                    )
                    if step not in relationships_path:
                        relationships_path.append(step)

        root_causes: list[str] = []
        suppliers: list[str] = []
        affected_orders: list[dict[str, Any]] = []
        affected_clients: list[dict[str, Any]] = []
        backup_warehouses: list[str] = []
        for nid in visited_nodes:
            nd = self.graph.nodes[nid]
            ntype = nd.get("type")
            if ntype == "Proveedor":
                suppliers.append(f"{nid} ({nd.get('name')}): {nd.get('status')}")
                if nd.get("status") != "OPERATIVO":
                    root_causes.append(f"{nid} ({nd.get('name')}): {nd.get('status')}")
            elif ntype == "Orden_Pedido":
                client = next(
                    (v for v in self.graph.successors(nid)
                     if self.graph.edges[nid, v].get("relation") == "PERTENECE_A_CLIENTE"),
                    None,
                )
                affected_orders.append({"order_id": nid, "amount_usd": nd.get("amount_usd"),
                                        "status": nd.get("status"), "client_id": client})
            elif ntype in {"Cliente_Enterprise", "Cliente_Retail"}:
                affected_clients.append({"client_id": nid, "name": nd.get("name"),
                                         "tier": nd.get("tier"), "sla_hours": nd.get("sla_hours")})
            elif ntype == "Producto_SKU":
                for _, cd, ed in self.graph.out_edges(nid, data=True):
                    if (ed.get("relation") == "STOCK_RESPALDO_EN"
                            and self.graph.nodes[cd].get("capacity_status") == "STOCK_DISPONIBLE"):
                        label = f"{cd} ({self.graph.nodes[cd].get('name')})"
                        if label not in backup_warehouses:
                            backup_warehouses.append(label)

        return GraphTraversalTrace(
            query_entities=seeds,
            visited_nodes=visited_nodes,
            relationships_path=relationships_path,
            reasoning_paths=reasoning_paths,
            impact_summary={
                "no_entities_detected": not seeds,
                "suppliers_in_path": suppliers,
                "root_causes": root_causes,
                "affected_orders": affected_orders,
                "affected_clients": affected_clients,
                "backup_warehouses": backup_warehouses,
                "total_hops_traversed": len(relationships_path),
            },
        )

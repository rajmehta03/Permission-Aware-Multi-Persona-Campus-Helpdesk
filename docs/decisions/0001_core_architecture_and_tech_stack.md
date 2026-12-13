# ADR 0001: Core Architecture, Local-First Deployment & Technology Stack

## Status
Accepted (Mandatory Requirement)

## Context
Educational institutions handle highly sensitive academic records, student evaluations, disciplinary notes, fee details, and parent contact information. Modern educational AI chatbots frequently rely on commercial third-party cloud APIs (such as OpenAI GPT-4, Microsoft Azure, and Backblaze B2, as seen in NAIA [Pabón et al., 2025]), which transmits protected institutional records across public networks and subjects universities to external compliance and governance risks. Furthermore, conventional RAG systems (as surveyed by Swacha & Gracel, 2025) lack role-based access control, retrieving institutional data before verifying permissions.

We must define an architecture for the Department of Computer Science and Engineering at SRM Institute of Science and Technology that guarantees data privacy, local data sovereignty, deterministic access control, and low latency on standard university hardware.

## Decision
We establish the following architectural invariants and core technology selections:

1. **Local-First AI Execution**:
   - All institutional data, relational records, knowledge graphs, vector indices, retrieval logic, and generative inference must remain strictly on local infrastructure.
   - Generative model: **Qwen 2.5** (3B or 4B parameter family) executed locally via **Ollama**.
   - Context window: Fixed at 4,096 tokens; single concurrent generation stream to match the development laptop's CPU/integrated memory profile (16 GB RAM, Intel Iris Xe).

2. **Deterministic Server-Side Authorization Before Retrieval**:
   - The LLM is strictly an untrusted component with zero permission-granting authority.
   - The server-side Python Policy Engine combines **Role-Based Access Control (RBAC)** and **Relationship-Based Access Control (ReBAC)** to authorize every request prior to database querying.
   - Deny-by-default is enforced across all endpoints.

3. **Hybrid GraphRAG Tri-Store**:
   - **MySQL 8.0**: Authoritative persistence for structured tabular records (students, attendance, marks, fees, audit logs).
   - **Neo4j**: Native property graph for institutional topologies (`PARENT_OF`, `TEACHES`, `ENROLLED_IN`, `BELONGS_TO`).
   - **Local Vector Database**: Semantic retrieval for unstructured policy documents, circulars, and handbooks, restricted by index-level metadata filters.

4. **User Interface**:
   - **Streamlit**: Selected for rapid, stateful, Python-native presentation of the five persona interfaces and the administrative governance trace dashboard.

5. **Tool Standardization**:
   - **Model Context Protocol (MCP)**: Standardized tool interfaces with mandatory `AuthorizationContext` validation on every tool call.

## Consequences

### Positive
- Zero institutional data leakage to commercial cloud providers.
- Mathematical certainty that protected records are never included in prompts for unauthorized users.
- Full provenance and explainability: every answer is tied to specific database IDs or document chunk references.
- Operable on standard university laptops without requiring expensive enterprise GPUs.

### Negative / Trade-offs
- Local inference speed on CPU/Iris Xe is slower (approx. 10–25 tokens/second) compared to cloud-hosted frontier models.
- Context window must be kept compact (4,096 tokens) to prevent memory swapping.
- Requires local maintenance of MySQL and Neo4j database services.

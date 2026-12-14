# Enterprise MCP Hub

A GitHub-ready **Model Context Protocol (MCP)** hub unifying **Salesforce**, **Zendesk**, and **Zapier** behind canonical Pydantic schemas, strict **read vs. guarded-write** separation with SQLite-backed **idempotency keys**, **`MOCK_MODE=true`** local adapters (zero API keys required) alongside real **`httpx`** REST adapter stubs, and a **LangGraph** MCP client demo powered by local **Ollama (`qwen3`)**.

**Live Docs (GitHub Pages):** https://melvincarassco.github.io/enterprise-mcp-hub/

---

## Architecture

```mermaid
flowchart TD
    User["User / CLI Prompt"] --> LG["LangGraph Client Agent (Ollama qwen3)"]
    LG -->|"Read tool calls (readOnlyHint=true)"| ReadNode["read_tools (ToolNode)"]
    LG -->|"Write tool calls (readOnlyHint=false)"| HITL["write_approval_gate (LangGraph interrupt)"]
    HITL -->|"Approved"| WriteNode["write_tools (ToolNode)"]
    HITL -->|"Denied"| LG
    ReadNode -->|"MCP stdio JSON-RPC"| Hub["Enterprise MCP Hub (MCPServer)"]
    WriteNode -->|"MCP stdio JSON-RPC"| Hub
    LG -->|"No tool calls / max steps"| Final["Final Summary"]

    subgraph HubCore ["Enterprise MCP Hub"]
        Hub --> ReadTools["Read Tools: sf_get_customer, zd_list_tickets, zd_get_ticket, hub_get_customer_360"]
        Hub --> Guard["GuardrailEngine + IdempotencyStore (SQLite SHA-256)"]
        Guard -->|"confirm_write=false"| DryRun["Dry-Run Preview"]
        Guard -->|"Duplicate key + same payload"| Replay["Cached Replay (replayed=true)"]
        Guard -->|"confirm_write=true + new key"| WriteTools["Guarded Write Tools: zd_create_ticket, zd_add_ticket_comment, sf_update_customer_tier, zapier_trigger_workflow"]
    end

    ReadTools --> Reg["AdapterRegistry (MOCK_MODE=true | false)"]
    WriteTools --> Reg

    Reg --> SF["Salesforce (Mock / REST v61.0)"]
    Reg --> ZD["Zendesk (Mock / Support API v2)"]
    Reg --> ZAP["Zapier (Mock / Catch Hook)"]
```

---

## Key Design Patterns

| Pattern | Implementation | Where to Look |
| :--- | :--- | :--- |
| **Canonical Schemas** | Vendor-agnostic `CustomerRecord`, `SupportTicket`, `Customer360View`, and `WriteActionResult` with email normalization & `extra="forbid"` | [schemas.py](src/enterprise_mcp_hub/schemas.py) |
| **Read vs. Guarded Write** | MCP `ToolAnnotations(read_only_hint=...)` + `GuardrailEngine` requiring `confirm_write=True` (otherwise safe `dry_run` preview) | [guardrails.py](src/enterprise_mcp_hub/guardrails.py), [server.py](src/enterprise_mcp_hub/server.py) |
| **Idempotency Keys** | SQLite `IdempotencyStore` hashing `(tool_name, payload)` with SHA-256: replays identical retries and raises `IdempotencyConflictError` on payload mismatch | [idempotency.py](src/enterprise_mcp_hub/idempotency.py) |
| **Mock + Real HTTP Stubs** | `MOCK_MODE=true` stateful in-memory adapters + `httpx.AsyncClient` stubs (`HttpSalesforceAdapter`, `HttpZendeskAdapter`, `HttpZapierAdapter`) | [adapters/](src/enterprise_mcp_hub/adapters/) |
| **LangGraph + MCP Bridge** | Spawns the MCP server over `stdio`, converts MCP `input_schema` to LangChain `StructuredTool`s, and gates writes via `interrupt()` | [mcp_bridge.py](src/enterprise_mcp_hub/client/mcp_bridge.py), [graph.py](src/enterprise_mcp_hub/client/graph.py) |

---

## MCP Tool Catalog

### Read Tools (`readOnlyHint=True`)
- `sf_get_customer(query)` — Look up a canonical `CustomerRecord` by email, company name, or ID.
- `zd_list_tickets(customer_email, status, limit)` — List canonical `SupportTicket` records.
- `zd_get_ticket(ticket_id)` — Fetch a single `SupportTicket` by canonical or Zendesk ID.
- `hub_get_customer_360(customer_email)` — Correlate Salesforce CRM account + Zendesk tickets into a `Customer360View`.
- `hub_get_audit_log(limit)` — Inspect recent read/write hub audit events.

### Guarded Write Tools (`readOnlyHint=False`, `idempotentHint=True`)
Every guarded write tool requires `idempotency_key` and defaults to `confirm_write=False` (dry-run preview):
- `zd_create_ticket(requester_email, subject, description, idempotency_key, priority, tags, confirm_write)`
- `zd_add_ticket_comment(ticket_id, comment, idempotency_key, public, new_status, confirm_write)`
- `sf_update_customer_tier(customer_id, idempotency_key, new_tier, account_status, note, confirm_write)`
- `zapier_trigger_workflow(workflow_name, payload, idempotency_key, confirm_write)`

### MCP Resources
- `hub://schemas/canonical` — JSON Schemas for all canonical models.
- `hub://status` — Active mode (`mock` / `http`), write policy, and registered tool lists.

---

## Quickstart

### 1. Install Dependencies
```bash
uv sync
cp .env.example .env
```

### 2. Run the Standard MCP Server (`MOCK_MODE=true`)
```bash
MOCK_MODE=true uv run enterprise-mcp-hub
```
You can connect any standard MCP client (Claude Desktop, Cursor, MCP Inspector, or the built-in LangGraph client) over `stdio`.

### 3. Run the LangGraph + Ollama (`qwen3`) Client Demo
Ensure Ollama is running locally with `qwen3`:
```bash
ollama serve
ollama pull qwen3
```
Then run the demo (spawns the MCP server over `stdio` automatically):
```bash
MOCK_MODE=true uv run enterprise-mcp-demo
```
Use `--auto-approve` to skip the interactive `[y/N]` HITL prompt, or `--prompt "..."` to test custom workflows.

### 4. Switching to Live HTTP Adapters (`MOCK_MODE=false`)
Set `MOCK_MODE=false` in `.env` and populate `ZENDESK_*`, `SALESFORCE_*`, and `ZAPIER_WEBHOOK_URL`. Missing credentials fail fast at startup with `ConfigurationError`.

---

## Testing & Quality Checks

The pytest suite runs 100% locally with zero API keys and zero external LLM calls (using `respx` for HTTP stub verification and `ScriptedChatModel` for LangGraph CI):

```bash
uv run pytest -v
uv run ruff check .
uv run mypy src
```

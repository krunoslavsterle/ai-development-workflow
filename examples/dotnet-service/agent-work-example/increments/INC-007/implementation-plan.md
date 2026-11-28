# Invoice PDF export — Implementation Overview (illustrative)

- Execution: INC-007 · Plan revision 1 · Approved by tech lead (planning thread)
- Objective: `GET /invoices/{id}/pdf` returns a PDF rendering of the invoice.
- Shared renderer contract in [context.md](context.md).

- [T01](tasks/T01.md) — PDF rendering service
- [T02](tasks/T02.md) — Export endpoint

Integrate T01 before reserving T02 so the endpoint uses the approved renderer interface.
Run build and unit tests for each attempt. Run integration tests and independent review on
the final integration commit before closeout.

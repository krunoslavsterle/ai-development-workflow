# Invoice PDF export — Implementation Overview (illustrative)

- Execution: INC-007 · Plan revision 1 · Approved by tech lead (planning thread)
- Objective: `GET /invoices/{id}/pdf` returns a PDF rendering of the invoice.
- Contract: `IInvoicePdfRenderer.Render(Invoice) -> byte[]` (T01) is used by the endpoint (T02).

| Task | Title | Workstream | Depends on | Worker / reasoning | Review |
|---|---|---|---|---|---|
| T01 | PDF rendering service | export | - | worker-strong / medium | full |
| T02 | Export endpoint | export | T01 | worker-weak / low (thin endpoint, known pattern) | full |

Validation: build + unit tests per task (worker); integration tests once for the package.

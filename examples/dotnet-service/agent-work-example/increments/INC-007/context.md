# Context (illustrative)

- Base commit: 89abcdef0123456789abcdef0123456789abcdef
- Existing: `src/Billing/Api/InvoicesController.cs` (endpoint pattern), `src/Billing/Invoice.cs`.
- Pattern: services registered in `src/Billing/ServiceRegistration.cs`; tests in `tests/Billing.Tests/`.
- Planned: `IInvoicePdfRenderer` in `src/Billing/Export/`.

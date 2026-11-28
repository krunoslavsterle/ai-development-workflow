# Shared context (illustrative)

- Systems: `docs/architecture/systems/towers.md`, `docs/architecture/systems/save-system.md`.
- Contract: `TowerUpgradeState { towerId, level }` owned by `UpgradeService` (PLANNED).
- Existing: `Assets/Scripts/Towers/TowerController.cs` creates towers; `Assets/Scripts/Save/SaveService.cs` (format v3).
- T01 owns the upgrade contract. T02 consumes the integrated contract. T03 can proceed independently against the shared art brief.

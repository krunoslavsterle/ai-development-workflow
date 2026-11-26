# Shared context (illustrative)

- Base commit: 0123456789abcdef0123456789abcdef01234567
- Systems: `docs/architecture/systems/towers.md`, `docs/architecture/systems/save-system.md`.
- Contract: `TowerUpgradeState { towerId, level }` owned by `UpgradeService` (PLANNED).
- Existing: `Assets/Scripts/Towers/TowerController.cs` creates towers; `Assets/Scripts/Save/SaveService.cs` (format v3).

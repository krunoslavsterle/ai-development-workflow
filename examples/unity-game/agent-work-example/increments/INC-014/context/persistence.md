# Persistence context (illustrative)

| Path / symbol | Responsibility | Why relevant |
|---|---|---|
| `Assets/Scripts/Save/SaveService.cs` `Serialize/Deserialize` | save format v3 | add upgrade state, migrate v3 -> v4 |
| `Assets/Tests/EditMode/Save/SaveMigrationTests.cs` | migration tests | extend with v3 -> v4 case |

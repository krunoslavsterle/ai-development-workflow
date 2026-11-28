# Validation for the Unity example

- Run `compile` and `asset-import` in their assigned task worktrees.
- Run `editmode-tests` and `player-build` on the exact integration commit before review.
  The EditMode wrapper records counts from the current NUnit 3 XML report and saves the
  raw report under the checkout's Git-ignored `Logs/TestResults/`. [NUnit result format](https://docs.nunit.org/articles/nunit/technical-notes/usage/Test-Result-XML-Format.html)
- Confirm the gameplay and art checks with `aidf package <id> accept --manual-check ...`.
- The Editor steps share the resource ID `unity-editor:local`. Use the same ID in every
  checkout that shares the physical resource.

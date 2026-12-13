# Production incident register

Live defects for Track 1 (W1) release coordination. These are not enhancement candidates.

| ID | Status | Surface | Summary |
|---|---|---|---|
| PI-2026-12-12-planner-series-delete | On the production baseline as `e40f63f5`. Also present in the W3 candidate. Deployment remains with W1. | Washpro and VeeWash Operations Planner → Tasks | Deleting a recurring series saves immediately, then Save Draft can say the draft has no changes while the screen still says unsaved. |

## PI-2026-12-12-planner-series-delete

Reported from Washpro Operations Planner → Tasks. Deleting a recurring series and clicking Save Draft showed three messages together:

- Nothing in this draft is different from the saved week.
- Updated the task draft. Not saved.
- Unsaved changes.

### What production does

- This occurrence, this date forward, and the entire series are saved immediately. They do not wait for Save Draft.
- The series rule is stopped when that employee was the last assignee. Open future occurrences are cancelled and are not generated again.
- A completed or in-progress assignment stays, including its audit record.
- One date, or this date forward, removes only that scope. Earlier dates and other employees stay.
- A one-time assignment still waits for Save Draft.

### Why the messages contradicted each other

The saved removal reloaded the week but left the previous draft in place. Save Draft then compared that draft with the week and found nothing new to write, without clearing the unsaved marker. A stale draft could also keep the removed task on screen until refresh.

### Correction

After an immediate removal, the saved rows leave the draft. If nothing else is unsaved, the unsaved marker clears and the notice says the removal is already saved. Other unsaved shift or task edits stay, and Undo still applies to those edits only. Save Draft on a draft with no real difference clears the unsaved marker instead of leaving it up.

The correction is on `origin/main` at `e40f63f5` and remains in the W3 candidate. Washpro Role Selection and the flexible-end default stay off until separately approved. W1 decides deployment.

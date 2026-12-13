# Washpro Attendance: W1 approval handoff

The change is separate from Planner `a161e283`. It is not deployed; production configuration has not been changed. Keep Washpro Category & Role Tracking off while verifying the configuration.

## Expected picker

- **Rinse**, using the existing `/assets/role-family-rinse.png?v=nobg2`: Wash-Dry and Fold under the existing Rinse Wash & Fold category, and Hang Dry under Rinse Hang Dry.
- **Washpro**, using the existing imported `frontend/src/assets/Washpro.png`: Wash-Dry and Fold. Each offers YWCA, DHS and DropOff/PD, in that order. The Rinse roles have no customer step. There is no Sort or combined Wash-Dry-Fold card.
- VeeWash keeps its current settings and legacy role picker, including its existing Non-Rinse card and logo.

Payroll → Categories & Roles has a **Preview employee role picker** button that works while tracking is off. It uses the same selector and role/customer tree as attendance. Edit the employee display label in the role library independently of the stored role code. Category and assignment arrows control order; categories within a section are visited in category order. For logo overrides the first configured logo URL in that section wins; clearing the override for Rinse or Washpro restores the original asset. Unlinking a role deactivates the assignment and retains the link ID for history and relinking.

## Review and apply are separate

1. Reconcile this attendance-only branch into W1's intended release base. The candidate starts from `a161e283`; it does not bring along other release tracks.
2. With the target database environment, run `python -m backend.scripts.washpro_attendance_setup` **without flags**. This read-only preview prints the current Washpro flag, row counts, existing IDs, field-level changes, and a SHA-256 digest. It works before the presentation migration. Review any existing assignments or customer links it proposes deactivating. It stops on ambiguous legacy categories or roles rather than guessing which ID to use.
3. Only after approval, verify the existing category/role schema and `backend/sql/attendance_role_customers_v1.sql` are installed, then apply `backend/sql/attendance_picker_presentation_v1.sql`. The new nullable columns do not set a flag or rewrite any organization’s rows. Re-run the preview after the schema step and review any difference.
4. With Washpro tracking still off, run `python -m backend.scripts.washpro_attendance_setup --apply <reviewed SHA-256>`. The script refuses if tracking is on or the reviewed data has changed. Save the preview and the IDs printed for newly inserted rows. Before any activation, open the Maintenance preview and confirm the exact cards and customer choices above. Activation requires its own approval.

On the isolated Washpro snapshot: categories 2 → 3, role definitions 3 → 4 (existing Sort ID retained), active category–role assignments 4 → 5, customers 3 → 3 and scoped customer links 6 → 6. The existing Wash-Dry and Fold IDs were reused. Actual production IDs and counts are only those printed by the target preview. The setup does not update attendance segments, customer-choice history, payroll, permissions, flags, or VeeWash. The isolated check applied the schema twice and verified the setup produced no further edits on a second pass.

## Rollback

Before commit, the setup rolls back the transaction on error. After commit, leave all tables and columns in place. Keep tracking off, restore only the modified fields from the saved preview by Washpro organization and row ID, and deactivate newly created assignments, category/role definitions, and customer links/rows by their recorded IDs. Compare the current values to the applied state first so later Maintenance edits aren’t overwritten. Never delete or recreate a historical role, attendance segment, or customer choice. Code can be reverted separately from configuration.

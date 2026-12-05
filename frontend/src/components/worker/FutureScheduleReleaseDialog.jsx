import {
  Button,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  List,
  ListItem,
  ListItemText,
  Typography,
} from "@mui/material";
import { releaseFutureSchedule } from "../../api";

const DAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];

export default function FutureScheduleReleaseDialog({ prompt, onClose, onDone, onError }) {
  if (!prompt?.future_schedule) return null;
  const schedule = prompt.future_schedule;
  const shifts = schedule.shifts || [];
  const tasks = schedule.tasks || [];

  async function release() {
    try {
      await releaseFutureSchedule(prompt.userId, {
        confirm: true,
        effective_date: schedule.effective_date,
      });
      onDone?.();
    } catch (error) {
      onError?.(error.response?.data?.error || "Could not remove the future assignments.");
    }
  }

  return (
    <Dialog open onClose={onClose} maxWidth="sm" fullWidth>
      <DialogTitle>Future assignments stay until you confirm</DialogTitle>
      <DialogContent>
        <Typography variant="body2" sx={{ mb: 1 }}>
          Employment was saved. Effective {schedule.effective_date}. These future shifts and tasks
          for this employee are still on the schedule. Other people on a shared task are not removed.
          Past work stays.
        </Typography>
        <List dense>
          {shifts.map((shift, index) => (
            <ListItem key={`shift-${index}`}>
              <ListItemText
                primary={`Shift · ${DAYS[shift.day_of_week] || "Day"} · week of ${shift.week_start}`}
                secondary={[shift.start_time, shift.end_time].filter(Boolean).join("–") || shift.role || ""}
              />
            </ListItem>
          ))}
          {tasks.map((task) => (
            <ListItem key={`task-${task.id}`}>
              <ListItemText
                primary={`Task · ${task.role} · ${DAYS[task.day_of_week] || "Day"} · week of ${task.week_start}`}
                secondary={(task.kept_participants || []).length
                  ? `Stays with ${(task.kept_participants || []).map((person) => person.display_name || `Employee ${person.user_id}`).join(", ")}`
                  : "Only this employee"}
              />
            </ListItem>
          ))}
        </List>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Keep future assignments</Button>
        <Button color="warning" variant="contained" onClick={release}>Remove this employee&apos;s future assignments</Button>
      </DialogActions>
    </Dialog>
  );
}

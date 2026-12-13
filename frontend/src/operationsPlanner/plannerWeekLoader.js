// Only the latest request may update the displayed week. An explicit navigation
// invalidates immediately, before the next render starts its request.
export function createPlannerWeekLoader({ getFlags, getWeek, onFlags, onDisabled, onWeek }) {
  let generation = 0;
  return {
    invalidate() {
      generation += 1;
    },
    async load(weekStart, { refreshFlags = true, onError } = {}) {
      const request = ++generation;
      try {
        if (refreshFlags) {
          const flags = await getFlags();
          if (request !== generation) return undefined;
          onFlags(flags);
          if (!flags?.manager_pilot) {
            onDisabled();
            return undefined;
          }
        }
        const week = await getWeek(weekStart);
        if (request === generation) onWeek(week, weekStart);
        return week; // Save verification can still inspect its own response.
      } catch (error) {
        if (!onError) throw error;
        if (request === generation) onError(error);
        return undefined;
      }
    },
  };
}

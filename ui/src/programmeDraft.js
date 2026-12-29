// Programme settings as cells, so that rateDraft.js can keep the edited ones.
const byStage = 'stage:'
const parseDays = (text) => (text.trim() ? text.trim().split(/[\s,]+/) : [])

export function calendarCells(calendar) {
  return {
    plan: {
      start: calendar.start,
      workdays: [...calendar.workdays].sort().join(' '),
      holidays: calendar.holidays.join(', '),
      source: '',
    },
    off: Object.fromEntries(
      Object.entries(calendar.crew_holidays).map(([crew, days]) => [crew, days.join(', ')]),
    ),
    ...Object.fromEntries(
      Object.entries(calendar.resources).map(([stage, { crew, per_day }]) => [
        byStage + stage,
        { crew, per_day },
      ]),
    ),
  }
}

export const stageCell = (stage) => byStage + stage
export const workdaysOf = (cells) => parseDays(cells.plan.workdays).map(Number)

export function toggleWorkday(cells, day) {
  const days = workdaysOf(cells)
  return (days.includes(day) ? days.filter((d) => d !== day) : [...days, day]).sort().join(' ')
}

export function calendarFrom({ plan, off, ...stages }) {
  return {
    start: plan.start,
    source: plan.source,
    workdays: workdaysOf({ plan }),
    holidays: parseDays(plan.holidays),
    crew_holidays: Object.fromEntries(
      Object.entries(off)
        .filter(([, days]) => days.trim())
        .map(([crew, days]) => [crew, parseDays(days)]),
    ),
    resources: Object.fromEntries(
      Object.entries(stages).map(([key, { crew, per_day }]) => [
        key.slice(byStage.length),
        { crew: crew.trim(), per_day: Number(per_day) },
      ]),
    ),
  }
}

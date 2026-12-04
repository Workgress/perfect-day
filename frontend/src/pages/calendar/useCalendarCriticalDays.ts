import { useQuery } from '@tanstack/react-query'
import { getBiorhythmCriticalDays } from '@/shared/api/biorhythm'
import { BIORHYTHM_CYCLES, type BiorhythmCriticalDay } from '@/shared/model/biorhythm'
import { useSessionStore } from '@/stores/session'
import { taskSessionRequest } from '@/pages/today/taskSessionRequest'

export function calendarCriticalLabel(day: BiorhythmCriticalDay) {
  const cycles = [...new Set(day.crossings.map(({ cycle }) => cycle))]
  return `Отметка у нуля · ${cycles.map((cycle) => BIORHYTHM_CYCLES[cycle].label.toLowerCase()).join(' и ')} ${cycles.length === 1 ? 'цикл' : 'циклы'}`
}

export function useCalendarCriticalDays(from: string, to: string) {
  const generation = useSessionStore((state) => state.generation)
  const owner = useSessionStore((state) => state.ownerId)
  const timezone = useSessionStore((state) => state.timezone)
  const birthDate = useSessionStore((state) => state.user?.birthDate)
  const birthTime = useSessionStore((state) => state.user?.birthTime)
  const status = useSessionStore((state) => state.status)
  const enabled = status === 'authenticated' && Boolean(birthDate)
  const query = useQuery({
    queryKey: [
      'biorhythms',
      'critical-days',
      generation,
      owner,
      timezone,
      birthDate,
      birthTime,
      from,
      to,
    ],
    enabled,
    queryFn: ({ signal }) =>
      taskSessionRequest(
        generation,
        async (requestSignal) => {
          const result = await getBiorhythmCriticalDays({ from, to }, requestSignal)
          if (result.timezone !== timezone) throw new Error('Часовой пояс профиля изменился.')
          return result
        },
        signal,
      ),
    retry: false,
    gcTime: 0,
  })
  return { ...query, enabled }
}

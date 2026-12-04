import { useQuery } from '@tanstack/react-query'
import { getBiorhythmSeries } from '@/shared/api/biorhythm'
import { useSessionStore } from '@/stores/session'
import { taskSessionRequest } from '@/pages/today/taskSessionRequest'

export function useCalendarBiorhythms(from: string, to: string) {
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
      'calendar-week',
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
          const result = await getBiorhythmSeries({ from, to, step: 'day' }, requestSignal)
          if (result.timezone !== timezone) throw new Error('Часовой пояс профиля изменился.')
          return result
        },
        signal,
      ),
    retry: false,
    staleTime: 60_000,
    gcTime: 0,
  })
  return { ...query, enabled }
}

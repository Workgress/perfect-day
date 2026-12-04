import { useQuery } from '@tanstack/react-query'
import { getBiorhythmSnapshot } from '@/shared/api/biorhythm'
import { BIORHYTHM_CYCLES, type BiorhythmCycle } from '@/shared/model/biorhythm'
import { formatPercent } from '@/pages/biorhythms/biorhythmChartModel'
import { taskSessionRequest } from '@/pages/today/taskSessionRequest'
import { useSessionStore } from '@/stores/session'
import { Button } from '@/shared/ui/button/Button'
import styles from './SettingsPage.module.css'

export function SettingsBiorhythmSummary({
  birthDate,
  birthTime,
}: {
  birthDate: string
  birthTime: string
}) {
  const generation = useSessionStore((state) => state.generation)
  const timezone = useSessionStore((state) => state.timezone)
  const user = useSessionStore((state) => state.user)
  const current = birthDate === user?.birthDate && birthTime === (user?.birthTime ?? '')
  const query = useQuery({
    queryKey: [
      'biorhythms',
      'settings-now',
      generation,
      user?.id,
      user?.birthDate,
      user?.birthTime,
      timezone,
    ],
    queryFn: ({ signal }) =>
      taskSessionRequest(
        generation,
        async (requestSignal) => {
          const result = await getBiorhythmSnapshot({}, requestSignal)
          if (result.timezone !== timezone) throw new Error('Часовой пояс профиля изменился.')
          return result
        },
        signal,
      ),
    enabled: Boolean(user?.birthDate) && current,
    retry: false,
    staleTime: 30_000,
    refetchInterval: 60_000,
    gcTime: 0,
  })
  return (
    <div className={styles.biorhythmSummary} aria-live="polite">
      {!current ? (
        <p>Значения обновятся после сохранения даты рождения.</p>
      ) : query.isError ? (
        <>
          <p>Не удалось загрузить значения на сегодня.</p>
          <Button variant="ghost" size="s" onClick={() => void query.refetch()}>
            Повторить
          </Button>
        </>
      ) : !query.data || query.isFetching ? (
        <p>Сегодня: рассчитываем биоритмы…</p>
      ) : (
        <p>
          Сегодня:{' '}
          {(['physical', 'emotional', 'intellectual'] as BiorhythmCycle[])
            .map(
              (cycle) =>
                `${BIORHYTHM_CYCLES[cycle].label.toLowerCase()} ${formatPercent(Math.round(query.data.cycles[cycle].percent)).replace(' %', '\u00a0%')}`,
            )
            .join(' · ')}
        </p>
      )}
    </div>
  )
}

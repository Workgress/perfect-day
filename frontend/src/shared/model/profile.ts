import type { Chronotype } from './onboarding'

export type OnboardingStep = 'birth_date' | 'chronotype' | 'first_tasks'

export type ProfileDocument = {
  local?: boolean
  id: string
  email: string | null
  display_name: string | null
  profile: {
    birth_date: string | null
    birth_time: string | null
    timezone: string
    chronotype: Chronotype | null
    work_start: string
    work_end: string
    sleep_time: string
    wake_time?: string
    work_days?: number[]
    lunch_start?: string
    lunch_duration_min?: number
    short_break_duration_min?: number
    long_break_duration_min?: number
    short_break_after_min?: number
    long_break_after_min?: number
    intensity_gap_min?: number
  } | null
  onboarding: { completed_at: string | null; next_step: OnboardingStep | null }
}

export type ProfilePatch = Partial<NonNullable<ProfileDocument['profile']>> & {
  display_name?: string | null
}

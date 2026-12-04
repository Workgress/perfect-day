import type { SettingsDocument } from '@/shared/api/settings'

export function settingsFixture(): SettingsDocument {
  return {
    id: 'a90f0b22-9fc9-4ad0-9666-50c0bc839330',
    email: 'anna@example.com',
    display_name: 'Анна',
    profile: {
      birth_date: '2003-09-20',
      birth_time: null,
      chronotype: 'lark',
      timezone: 'Asia/Yekaterinburg',
      work_start: '08:00:00',
      work_end: '18:00:00',
      sleep_time: '23:00:00',
      wake_time: '07:00:00',
      work_days: [1, 2, 3, 4, 5],
      lunch_start: '12:00:00',
      lunch_duration_min: 60,
      short_break_duration_min: 15,
      long_break_duration_min: 30,
      short_break_after_min: 90,
      long_break_after_min: 120,
      intensity_gap_min: 10,
    },
    onboarding: { completed_at: '2026-11-06T08:00:00Z', next_step: null },
  }
}

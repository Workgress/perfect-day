import { Navigate, type RouteObject } from 'react-router'
import { AppLayout } from '@/app/layouts/AppLayout'
import { OnboardingLayout } from '@/app/layouts/OnboardingLayout'
import { RootLayout } from '@/app/layouts/RootLayout'
import { RouteErrorPage } from '@/pages/error/RouteErrorPage'
import { GuestOnly, OnboardingOnly, RequireAuth, RequireOnboarding } from './guards'
import { paths } from './paths'

const devRoutes: RouteObject[] = import.meta.env.DEV
  ? [
      {
        path: paths.kit,
        lazy: async () => ({ Component: (await import('@/pages/kit/KitPage')).KitPage }),
      },
      {
        path: paths.editTaskPreview,
        lazy: async () => ({
          Component: (await import('@/pages/today/EditTaskPreviewPage')).EditTaskPreviewPage,
        }),
      },
      {
        path: paths.timelinePreview,
        lazy: async () => ({
          Component: (await import('@/pages/today/TimelinePreviewPage')).TimelinePreviewPage,
        }),
      },
    ]
  : []

export const routes: RouteObject[] = [
  {
    element: <RootLayout />,
    errorElement: <RouteErrorPage />,
    HydrateFallback: () => null,
    children: [
      {
        path: paths.oauthCallback,
        lazy: async () => ({
          Component: (await import('@/pages/login/OAuthCallbackPage')).OAuthCallbackPage,
        }),
      },
      {
        path: paths.verifyEmail,
        lazy: async () => ({
          Component: (await import('@/pages/login/VerifyEmailPage')).VerifyEmailPage,
        }),
      },
      {
        path: paths.resetPassword,
        lazy: async () => ({
          Component: (await import('@/pages/login/ResetPasswordPage')).ResetPasswordPage,
        }),
      },
      {
        element: <GuestOnly />,
        children: [
          {
            path: paths.verificationSent,
            lazy: async () => ({
              Component: (await import('@/pages/login/EmailSentPage')).EmailSentPage,
            }),
          },
          {
            path: paths.login,
            lazy: async () => ({ Component: (await import('@/pages/login/LoginPage')).LoginPage }),
          },
          {
            path: paths.register,
            lazy: async () => ({ Component: (await import('@/pages/login/LoginPage')).LoginPage }),
          },
        ],
      },
      {
        element: <RequireAuth />,
        children: [
          {
            path: paths.onboarding.root,
            element: <OnboardingOnly />,
            children: [
              {
                element: <OnboardingLayout />,
                children: [
                  { index: true, element: <Navigate to={paths.onboarding.birthDate} replace /> },
                  {
                    path: paths.onboarding.birthDate,
                    lazy: async () => ({
                      Component: (await import('@/pages/onboarding/BirthDatePage')).BirthDatePage,
                    }),
                  },
                  {
                    path: paths.onboarding.chronotype,
                    lazy: async () => ({
                      Component: (await import('@/pages/onboarding/ChronotypePage')).ChronotypePage,
                    }),
                  },
                  {
                    path: paths.onboarding.firstTasks,
                    lazy: async () => ({
                      Component: (await import('@/pages/onboarding/FirstTasksPage')).FirstTasksPage,
                    }),
                  },
                ],
              },
            ],
          },
          {
            element: <RequireOnboarding />,
            children: [
              {
                element: <AppLayout />,
                children: [
                  { path: '/', element: <Navigate to={paths.today} replace /> },
                  {
                    path: paths.today,
                    lazy: async () => ({
                      Component: (await import('@/pages/today/TodayPage')).TodayPage,
                    }),
                    children: [
                      {
                        path: paths.taskDetails,
                        lazy: async () => ({
                          Component: (await import('@/pages/today/TaskPage')).TaskPage,
                        }),
                      },
                      {
                        path: paths.editTask,
                        lazy: async () => ({
                          Component: (await import('@/pages/today/TaskPage')).EditTaskPage,
                        }),
                      },
                      {
                        path: paths.newTask,
                        lazy: async () => ({
                          Component: (await import('@/pages/today/NewTaskPage')).NewTaskPage,
                        }),
                      },
                    ],
                  },
                  {
                    path: paths.calendar,
                    lazy: async () => ({
                      Component: (await import('@/pages/calendar/CalendarPage')).CalendarPage,
                    }),
                    children: [
                      {
                        path: paths.calendarTaskDetails,
                        lazy: async () => ({
                          Component: (await import('@/pages/calendar/CalendarTaskPage'))
                            .CalendarTaskPage,
                        }),
                      },
                      {
                        path: paths.calendarEditTask,
                        lazy: async () => ({
                          Component: (await import('@/pages/calendar/CalendarTaskPage'))
                            .CalendarEditTaskPage,
                        }),
                      },
                    ],
                  },
                  {
                    path: paths.biorhythms,
                    lazy: async () => ({
                      Component: (await import('@/pages/biorhythms/BiorhythmsPage'))
                        .BiorhythmsRoute,
                    }),
                  },
                  {
                    path: paths.settings,
                    lazy: async () => ({
                      Component: (await import('@/pages/settings/SettingsPage')).SettingsPage,
                    }),
                  },
                ],
              },
            ],
          },
        ],
      },
      ...devRoutes,
      {
        path: '*',
        lazy: async () => ({
          Component: (await import('@/pages/not-found/NotFoundPage')).NotFoundPage,
        }),
      },
    ],
  },
]

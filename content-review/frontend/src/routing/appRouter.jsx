import { createElement } from 'react'
import { createBrowserRouter } from 'react-router-dom'
import App from '../App.jsx'
import { lazyPage } from './LazyPage.jsx'
const ReportDetailPage = lazyPage(() => import('../features/reports/ReportDetailPage.jsx'))
import { APP_ROUTES } from './routes.js'
import { NotFoundPage, RootRedirect, RoutedPage, WeeklyRoutedPage } from './AppRoutes.jsx'
import { UnsavedChangesProvider } from './UnsavedChangesContext.jsx'

export function createAppRouter() {
  return createBrowserRouter([
    {
      element: (
        createElement(UnsavedChangesProvider, null, createElement(App))
      ),
      children: [
        { path: '/', element: createElement(RootRedirect) },
        ...APP_ROUTES.filter(route => !route.path.startsWith('/weekly')).map(route => ({ path: route.path, element: createElement(RoutedPage, { route }) })),
        { path: '/weekly/:scope?', element: createElement(WeeklyRoutedPage) },
        { path: '/reports/:reportId', element: createElement(ReportDetailPage) },
        { path: '*', element: createElement(NotFoundPage) },
      ],
    },
  ])
}

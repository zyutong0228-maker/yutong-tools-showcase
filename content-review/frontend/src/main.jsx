import { StrictMode, createElement } from 'react'
import { createRoot } from 'react-dom/client'
import { RouterProvider } from 'react-router-dom'
import './index.css'
import './styles/tokens.css'
import { createAppRouter } from './routing/appRouter.jsx'

const router = createAppRouter()

createRoot(document.getElementById('root')).render(
  createElement(StrictMode, null, createElement(RouterProvider, { router })),
)

import { StrictMode, createElement } from 'react'
import { createRoot } from 'react-dom/client'
import '../styles/tokens.css'
import Gallery from './Gallery.jsx'

createRoot(document.getElementById('gallery')).render(createElement(StrictMode, null, createElement(Gallery)))

import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import CloudDashboard from './CloudDashboard';
import './index.css';

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <CloudDashboard />
  </StrictMode>
);

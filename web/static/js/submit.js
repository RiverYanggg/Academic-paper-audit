// Seamless compatibility route for #/new -> delegates directly to the unified Home Hero upload experience.
import { dashboardView } from './dashboard.js';

export async function submitView(sub) {
  const openBenchmarks = sub === 'benchmarks';
  const cleanup = await dashboardView({ openBenchmarks });
  if (!openBenchmarks) {
    history.replaceState(null, '', '#/');
    window.scrollTo({ top: 0, behavior: 'smooth' });
  }
  return cleanup;
}

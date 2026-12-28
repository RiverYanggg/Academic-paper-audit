// Final report page (served inline by /api/jobs/:id/attest/export): print button + auto-print on ?print=1.
const btn = document.getElementById('print-btn');
if (btn) btn.addEventListener('click', () => window.print());
if (new URLSearchParams(location.search).get('print') === '1') {
  window.addEventListener('load', () => setTimeout(() => window.print(), 300));
}

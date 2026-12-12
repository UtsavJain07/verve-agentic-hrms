/*
 * How a payslip prints: on A4, in the light theme's inks whatever the screen
 * shows (paper is white), and with nothing moving. The workspace around it
 * (the sidebar, the top and bottom bars, toasts) hides itself in print. These
 * rules come with the sheet, so other pages print as before.
 */
export const PAYSLIP_PRINT_CSS = `
@media print {
  @page {
    size: A4;
    margin: 12mm 14mm;
  }
  html,
  html[data-theme] {
    color-scheme: light;
    --bg: #ffffff;
    --surface-1: #ffffff;
    --surface-2: #f7f5f1;
    --surface-3: #ece7df;
    --grout: rgb(26 28 34 / 0.14);
    --grout-strong: rgb(26 28 34 / 0.28);
    --text: #1a1c22;
    --text-muted: #4f5562;
    --terracotta: #b04a2e;
    --marigold: #8a5a00;
    --jade: #0b7350;
    --lapis: #3d5bd9;
    --vermilion: #c2261a;
    --glaze-shadow: none;
  }
  body {
    background: #ffffff;
  }
  main {
    padding: 0 !important;
  }
  *,
  *::before,
  *::after {
    animation: none !important;
    transition: none !important;
  }
}
`;

/** The print rules, as a style element beside the sheet (the page's policy allows inline styles). */
export function PayslipPrintStyles() {
  return <style>{PAYSLIP_PRINT_CSS}</style>;
}

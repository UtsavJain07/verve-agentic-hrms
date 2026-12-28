import { ChartView } from "@/components/charts/chart-view";
import type { GuardrailDayCount } from "@/lib/api/types";
import { guardrailChartData } from "@/lib/quality/guardrails";

/**
 * Guardrail events per day, stacked by the check that spoke, with a legend
 * and "Show as table". Checks past the chart's colours are added up as
 * "Other".
 */
export default function GuardrailChart({ byDay, days }: { byDay: GuardrailDayCount[]; days: number }) {
  const data = guardrailChartData(byDay, days);
  return <ChartView id="guardrail-chart" spec={data.spec} columns={data.columns} rows={data.rows} size="wide" headingLevel={3} />;
}

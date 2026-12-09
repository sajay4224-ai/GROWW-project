export const schemes = [
  {
    label: "Mid-Cap",
    name: "HDFC Mid-Cap Fund - Direct Growth",
    sourceUrl: "https://groww.in/mutual-funds/hdfc-mid-cap-fund-direct-growth",
  },
  {
    label: "Small-Cap",
    name: "HDFC Small-Cap Fund - Direct Growth",
    sourceUrl: "https://groww.in/mutual-funds/hdfc-small-cap-fund-direct-growth",
  },
  {
    label: "Large-Cap",
    name: "HDFC Large-Cap Fund - Direct Growth",
    sourceUrl: "https://groww.in/mutual-funds/hdfc-large-cap-fund-direct-growth",
  },
  {
    label: "Silver ETF FoF",
    name: "HDFC Silver ETF Fund of Fund - Direct Growth",
    sourceUrl: "https://groww.in/mutual-funds/hdfc-silver-etf-fof-direct-growth",
  },
  {
    label: "Multi-Cap",
    name: "HDFC Multi-Cap Fund - Direct Growth",
    sourceUrl: "https://groww.in/mutual-funds/hdfc-multi-cap-fund-direct-growth",
  },
] as const;

export const exampleQuestions = [
  "What is the expense ratio of HDFC Mid-Cap Fund?",
  "What is the exit load of HDFC Small-Cap Fund?",
  "What is the ELSS lock-in period?",
];

export const quickFacts = [
  "Expense Ratio",
  "Exit Load",
  "Min SIP",
  "Lock-in",
  "Riskometer",
  "Benchmark",
] as const;

export type QuickFact = (typeof quickFacts)[number];

export function questionForFact(schemeName: string, fact: QuickFact): string {
  const questions: Record<QuickFact, string> = {
    "Expense Ratio": `What is the expense ratio of ${schemeName}?`,
    "Exit Load": `What is the exit load for ${schemeName}?`,
    "Min SIP": `What is the minimum SIP amount for ${schemeName}?`,
    "Lock-in": `What is the lock-in period for ${schemeName}?`,
    Riskometer: `What is the riskometer for ${schemeName}?`,
    Benchmark: `What is the benchmark for ${schemeName}?`,
  };
  return questions[fact];
}

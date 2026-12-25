interface RingGaugeProps {
  percent: number;
  size?: number;
  strokeWidth?: number;
  label: string;
  sublabel?: string;
  tone?: "auto" | "blue" | "emerald" | "sky";
}

function resolveStrokeColor(percent: number, tone: RingGaugeProps["tone"]): string {
  if (tone === "emerald") return "#10b981";
  if (tone === "sky") return "#0ea5e9";
  if (tone === "blue") return "#2563eb";
  if (percent >= 85) return "#e11d48";
  if (percent >= 70) return "#f59e0b";
  return "#2563eb";
}

export function RingGauge({
  percent,
  size = 96,
  strokeWidth = 8,
  label,
  sublabel,
  tone = "auto",
}: RingGaugeProps) {
  const clamped = Math.max(0, Math.min(100, Number.isFinite(percent) ? percent : 0));
  const radius = (size - strokeWidth) / 2;
  const circumference = 2 * Math.PI * radius;
  const offset = circumference - (clamped / 100) * circumference;
  const color = resolveStrokeColor(clamped, tone);

  return (
    <div className="relative inline-flex shrink-0 items-center justify-center" style={{ width: size, height: size }}>
      <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} className="-rotate-90" aria-hidden="true">
        <circle
          cx={size / 2}
          cy={size / 2}
          r={radius}
          fill="none"
          stroke="currentColor"
          strokeWidth={strokeWidth}
          className="text-slate-200 dark:text-white/10"
        />
        <circle
          cx={size / 2}
          cy={size / 2}
          r={radius}
          fill="none"
          stroke={color}
          strokeWidth={strokeWidth}
          strokeLinecap="round"
          strokeDasharray={circumference}
          strokeDashoffset={offset}
          style={{ transition: "stroke-dashoffset 400ms cubic-bezier(0.16, 1, 0.3, 1), stroke 250ms ease" }}
        />
      </svg>
      <div className="absolute inset-0 flex flex-col items-center justify-center text-center">
        <span className="text-base font-bold tracking-tight text-slate-900 dark:text-white">{label}</span>
        {sublabel && <span className="text-[10px] font-medium text-slate-500 dark:text-slate-400">{sublabel}</span>}
      </div>
    </div>
  );
}

interface LiveSparklineProps {
  values: number[];
  max?: number;
  height?: number;
  stroke?: string;
  fill?: string;
  ariaLabel: string;
}

export function LiveSparkline({
  values,
  max,
  height = 56,
  stroke = "#2563eb",
  fill = "rgba(37, 99, 235, 0.12)",
  ariaLabel,
}: LiveSparklineProps) {
  const width = 240;
  const padY = 4;
  const usableH = height - padY * 2;
  const firstVal = values[0] ?? 0;
  const safeValues = values.length >= 2 ? values : [firstVal, firstVal];
  const computedMax = max ?? Math.max(1, ...safeValues) * 1.15;

  const points = safeValues.map((v, i) => {
    const x = (i / (safeValues.length - 1)) * width;
    const clamped = Math.max(0, Math.min(computedMax, v));
    const y = padY + usableH - (clamped / computedMax) * usableH;
    return [x, y] as const;
  });

  const linePath = points.map(([x, y], idx) => `${idx === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`).join(" ");
  const areaPath = `${linePath} L${width},${height} L0,${height} Z`;
  const lastPoint = points[points.length - 1] ?? ([width, height] as const);
  const [lastX, lastY] = lastPoint;

  return (
    <svg
      viewBox={`0 0 ${width} ${height}`}
      preserveAspectRatio="none"
      className="w-full overflow-visible"
      style={{ height }}
      role="img"
      aria-label={ariaLabel}
    >
      <line x1="0" y1={height * 0.25} x2={width} y2={height * 0.25} stroke="currentColor" strokeDasharray="3 4" className="text-slate-200 dark:text-white/[0.06]" />
      <line x1="0" y1={height * 0.5} x2={width} y2={height * 0.5} stroke="currentColor" strokeDasharray="3 4" className="text-slate-200 dark:text-white/[0.06]" />
      <line x1="0" y1={height * 0.75} x2={width} y2={height * 0.75} stroke="currentColor" strokeDasharray="3 4" className="text-slate-200 dark:text-white/[0.06]" />
      <path d={areaPath} fill={fill} />
      <path d={linePath} fill="none" stroke={stroke} strokeWidth="2" strokeLinejoin="round" strokeLinecap="round" vectorEffect="non-scaling-stroke" />
      <circle cx={lastX} cy={lastY} r="3" fill={stroke} />
    </svg>
  );
}

interface DualSparklineProps {
  primary: number[];
  secondary: number[];
  height?: number;
  primaryStroke?: string;
  secondaryStroke?: string;
  ariaLabel: string;
}

export function DualSparkline({
  primary,
  secondary,
  height = 68,
  primaryStroke = "#2563eb",
  secondaryStroke = "#10b981",
  ariaLabel,
}: DualSparklineProps) {
  const width = 300;
  const padY = 5;
  const usableH = height - padY * 2;
  const len = Math.max(2, primary.length, secondary.length);
  const pVals = primary.length >= 2 ? primary : Array.from({ length: len }, () => primary[0] ?? 0);
  const sVals = secondary.length >= 2 ? secondary : Array.from({ length: len }, () => secondary[0] ?? 0);
  const ceiling = Math.max(1024, ...pVals, ...sVals) * 1.15;

  const toPath = (arr: number[]) =>
    arr
      .map((v, i) => {
        const x = (i / Math.max(1, arr.length - 1)) * width;
        const y = padY + usableH - (Math.max(0, v) / ceiling) * usableH;
        return `${i === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`;
      })
      .join(" ");

  const pPath = toPath(pVals);
  const sPath = toPath(sVals);

  return (
    <svg
      viewBox={`0 0 ${width} ${height}`}
      preserveAspectRatio="none"
      className="w-full overflow-visible"
      style={{ height }}
      role="img"
      aria-label={ariaLabel}
    >
      <line x1="0" y1={height * 0.33} x2={width} y2={height * 0.33} stroke="currentColor" strokeDasharray="3 4" className="text-slate-200 dark:text-white/[0.06]" />
      <line x1="0" y1={height * 0.66} x2={width} y2={height * 0.66} stroke="currentColor" strokeDasharray="3 4" className="text-slate-200 dark:text-white/[0.06]" />
      <path d={`${pPath} L${width},${height} L0,${height} Z`} fill="rgba(37, 99, 235, 0.1)" />
      <path d={`${sPath} L${width},${height} L0,${height} Z`} fill="rgba(16, 185, 129, 0.1)" />
      <path d={pPath} fill="none" stroke={primaryStroke} strokeWidth="2" strokeLinejoin="round" strokeLinecap="round" vectorEffect="non-scaling-stroke" />
      <path d={sPath} fill="none" stroke={secondaryStroke} strokeWidth="2" strokeLinejoin="round" strokeLinecap="round" vectorEffect="non-scaling-stroke" />
    </svg>
  );
}

export function CoreHeatmapBars({ cores }: { cores: number[] }) {
  if (cores.length === 0) return null;
  return (
    <div className="grid grid-cols-4 gap-2 sm:grid-cols-6 md:grid-cols-8">
      {cores.map((pct, idx) => {
        const clamped = Math.max(0, Math.min(100, Math.round(pct)));
        const barColor =
          clamped >= 85
            ? "bg-rose-500"
            : clamped >= 65
              ? "bg-amber-500"
              : "bg-blue-600 dark:bg-blue-500";
        return (
          <div
            key={idx}
            title={`Core ${idx}: ${clamped}%`}
            className="cc-surface-subtle flex flex-col items-center gap-1.5 rounded-xl px-2 py-2"
          >
            <div className="flex h-12 w-3 items-end overflow-hidden rounded-full bg-slate-200/80 dark:bg-white/10">
              <div
                className={`w-full rounded-full transition-all duration-300 ${barColor}`}
                style={{ height: `${Math.max(6, clamped)}%` }}
              />
            </div>
            <div className="text-center leading-tight">
              <span className="block font-mono text-[10px] font-semibold text-slate-900 dark:text-white">
                {clamped}%
              </span>
              <span className="block font-mono text-[9px] text-slate-400">C{idx}</span>
            </div>
          </div>
        );
      })}
    </div>
  );
}

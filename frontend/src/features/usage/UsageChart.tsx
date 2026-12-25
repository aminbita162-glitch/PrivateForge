/** Stacked bars as SVG attributes: the policy of the page allows no inline style. */

import type { JSX } from "react";
import type { Bar } from "./series.js";

const WIDTH = 600;
const HEIGHT = 160;
const FOOT = 18;
const COLORS = 6;

export function colorOf(profiles: readonly string[], profile: string): string {
  return `series-${String(Math.max(0, profiles.indexOf(profile)) % COLORS)}`;
}

export interface UsageChartProps {
  bars: Bar[];
  profiles: readonly string[];
  label: string;
  format: (value: number) => string;
}

export function UsageChart({ bars, profiles, label, format }: UsageChartProps): JSX.Element {
  const top = Math.max(...bars.map(({ total }) => total), 0);
  const step = WIDTH / Math.max(bars.length, 1);
  const every = Math.ceil(bars.length / 6);
  return (
    <svg
      className="usage-chart"
      viewBox={`0 0 ${String(WIDTH)} ${String(HEIGHT + FOOT)}`}
      role="img"
      aria-label={label}
      direction="ltr"
    >
      {bars.map((bar, index) => {
        let y = HEIGHT;
        return (
          <g key={bar.start}>
            <title>{`${bar.start}: ${format(bar.total)}`}</title>
            {bar.parts.map(({ profile, value }) => {
              const height = top === 0 ? 0 : (value / top) * (HEIGHT - 4);
              y -= height;
              return (
                <rect
                  key={profile}
                  className={colorOf(profiles, profile)}
                  x={index * step + step * 0.1}
                  y={y}
                  width={step * 0.8}
                  height={height}
                />
              );
            })}
            {index % every === 0 && (
              <text x={index * step + step * 0.1} y={HEIGHT + FOOT - 4}>
                {bar.start.slice(2)}
              </text>
            )}
          </g>
        );
      })}
      <line x1={0} x2={WIDTH} y1={HEIGHT} y2={HEIGHT} />
    </svg>
  );
}

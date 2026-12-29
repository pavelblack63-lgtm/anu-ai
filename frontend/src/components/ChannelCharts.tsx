import { ChevronDown } from "lucide-react";
import { useId, useState } from "react";
import { Link } from "react-router-dom";

import { formatNumber } from "@/lib/utils";
import type { ActivityMonth } from "@/types";

const months = ["Янв", "Фев", "Мар", "Апр", "Май", "Июн", "Июл", "Авг", "Сен", "Окт", "Ноя", "Дек"];
function label(key: string) {
  return months[Number(key.slice(5)) - 1];
}

// The end date comes from the archive, which may be older than today's date.
export function activityWindow(rows: ActivityMonth[], period: number): ActivityMonth[] {
  if (!rows.length) return [];
  const byMonth = new Map(rows.map((row) => [row.month, row]));
  const [year, last] = rows[rows.length - 1].month.split("-").map(Number);
  const window: ActivityMonth[] = [];
  for (let i = period; i > 0; i--) {
    const month = new Date(Date.UTC(year, last - i, 1)).toISOString().slice(0, 7);
    if (month >= rows[0].month) {
      window.push(byMonth.get(month) ?? { month, total: 0, with_text: 0 });
    }
  }
  return window;
}

function scaleTop(max: number) {
  const magnitude = 10 ** Math.floor(Math.log10(Math.max(1, max / 4)));
  return Math.ceil(max / 4 / magnitude) * magnitude * 4 || 4;
}

export function ActivityChart({ activity }: { activity: ActivityMonth[] }) {
  const [period, setPeriod] = useState(12);
  const [index, setIndex] = useState<number | null>(null);
  const gradient = useId();
  const data = activityWindow(activity, period);
  const active = index === null ? null : data[index];
  const top = scaleTop(Math.max(0, ...data.map((item) => item.total)));
  const x = (n: number) => (data.length === 1 ? 50 : (100 * n) / (data.length - 1));
  const y = (count: number) => 100 - (count / top) * 100;
  const path = (key: "total" | "with_text") =>
    data
      .map((row, i) => {
        if (!i) return "M" + x(i) + " " + y(row[key]);
        const step = (x(i) - x(i - 1)) * 0.36;
        return (
          "C" +
          (x(i - 1) + step) +
          " " +
          y(data[i - 1][key]) +
          " " +
          (x(i) - step) +
          " " +
          y(row[key]) +
          " " +
          x(i) +
          " " +
          y(row[key])
        );
      })
      .join(" ");
  const firstYear = data[0]?.month.slice(0, 4);
  const lastYear = data.at(-1)?.month.slice(0, 4);
  const year = firstYear === lastYear ? firstYear : firstYear + "–" + lastYear;

  return (
    <section className="studio-panel activity-card">
      <div className="panel-heading">
        <h2>Активность канала</h2>
        {!!data.length && (
          <div className="period-picker">
            <select
              aria-label="Период графика"
              value={period}
              onChange={(event) => {
                setPeriod(Number(event.target.value));
                setIndex(null);
              }}
            >
              <option value="12">12 месяцев</option>
              <option value="6">6 месяцев</option>
              <option value="3">3 месяца</option>
            </select>
            <ChevronDown size={16} aria-hidden />
          </div>
        )}
      </div>
      {!data.length ? (
        <div className="studio-blank">Для графика нужны сообщения из архива</div>
      ) : (
        <>
          <div className="chart-caption">
            <span>Все сообщения</span>
            <span>С текстом</span>
            <time>{year}</time>
          </div>
          <div
            className="activity-plot"
            onPointerLeave={() => setIndex(null)}
            onPointerMove={(event) => {
              const box = event.currentTarget.getBoundingClientRect();
              setIndex(
                Math.max(
                  0,
                  Math.min(
                    data.length - 1,
                    Math.round(((event.clientX - box.left) / box.width) * (data.length - 1)),
                  ),
                ),
              );
            }}
            onBlur={() => setIndex(null)}
          >
            {[0, 1, 2, 3, 4].map((tick) => (
              <div key={tick} className="chart-grid" style={{ bottom: tick * 25 + "%" }}>
                <span>{formatNumber((tick * top) / 4)}</span>
              </div>
            ))}
            <svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden>
              <defs>
                <linearGradient id={gradient} x1="0" x2="0" y1="0" y2="1">
                  <stop offset="0" stopColor="var(--plot-main)" stopOpacity=".17" />
                  <stop offset="1" stopColor="var(--plot-main)" stopOpacity=".012" />
                </linearGradient>
              </defs>
              {data.length > 1 && (
                <path d={path("total") + " L100 100 L0 100 Z"} fill={"url(#" + gradient + ")"} />
              )}
              <path
                d={path("total")}
                fill="none"
                stroke="var(--plot-main)"
                strokeWidth="2.5"
                vectorEffect="non-scaling-stroke"
              />
              <path
                d={path("with_text")}
                fill="none"
                stroke="var(--plot-gold)"
                strokeWidth="2"
                vectorEffect="non-scaling-stroke"
              />
            </svg>
            {data.map((row, i) => (
              <button
                key={row.month}
                className={"plot-column" + (index === i ? " selected" : "")}
                style={{ left: x(i) + "%", width: Math.min(12, 100 / data.length) + "%" }}
                onFocus={() => setIndex(i)}
                onClick={() => setIndex(i)}
                aria-label={
                  label(row.month) +
                  " " +
                  row.month.slice(0, 4) +
                  ", всего " +
                  row.total +
                  ", с текстом " +
                  row.with_text
                }
              >
                <i style={{ top: y(row.total) + "%" }} />
                <i style={{ top: y(row.with_text) + "%" }} />
                <span className={data.length > 6 && i % 2 ? "tick-alternate" : undefined}>
                  {label(row.month)}
                </span>
              </button>
            ))}
            {active && index !== null && (
              <div
                className="plot-tooltip"
                role="status"
                style={{ left: x(index) + "%", transform: "translateX(-" + x(index) + "%)" }}
              >
                <strong>
                  {label(active.month)} {active.month.slice(0, 4)}
                </strong>
                <div>
                  Всего <b>{active.total}</b>
                </div>
                <div>
                  С текстом <b>{active.with_text}</b>
                </div>
              </div>
            )}
          </div>
        </>
      )}
    </section>
  );
}

export function rubricSlices(distribution: Record<string, number>) {
  const entries = Object.entries(distribution)
    .filter(([, count]) => count > 0)
    .sort((a, b) => b[1] - a[1]);
  if (entries.length <= 5) return entries;
  const tail = entries.slice(4).reduce((sum, [, count]) => sum + count, 0);
  return [...entries.slice(0, 4), ["Остальные", tail] as [string, number]];
}

export function RubricChart({ distribution }: { distribution: Record<string, number> }) {
  const [hover, setHover] = useState<number | null>(null);
  const rows = rubricSlices(distribution);
  const sum = rows.reduce((total, [, count]) => total + count, 0);
  const active = hover !== null && rows[hover] ? rows[hover] : null;
  const percentage = (n: number) =>
    ((n * 100) / sum).toLocaleString("ru-RU", { maximumFractionDigits: 1 }) + "%";
  let offset = 0;
  if (!sum)
    return (
      <div className="studio-blank">
        <span>Пока нет сообщений с рубриками</span>
        <Link to="/analysis">Перейти к анализу</Link>
      </div>
    );
  return (
    <div className="rubric-content">
      <div className="rubric-ring" aria-hidden="true">
        <svg viewBox="0 0 120 120">
          {rows.map(([name, count], i) => {
            const size = (count / sum) * 100;
            const gap = rows.length > 1 ? Math.min(0.65, size / 4) : 0;
            const start = offset;
            offset += size;
            return (
              <circle
                key={i}
                pathLength={100}
                cx="60"
                cy="60"
                r="48"
                fill="none"
                stroke={"var(--slice-" + i + ")"}
                strokeWidth={hover === i ? 20 : 16}
                strokeDasharray={size - gap + " " + (100 - size + gap)}
                strokeDashoffset={-start}
                transform="rotate(-90 60 60)"
                onPointerEnter={() => setHover(i)}
                onPointerLeave={() => setHover(null)}
              >
                <title>{name + " · " + formatNumber(count)}</title>
              </circle>
            );
          })}
        </svg>
        <div>
          <strong>{formatNumber(active ? active[1] : sum)}</strong>
          <span>{active ? percentage(active[1]) : "с рубрикой"}</span>
        </div>
      </div>
      <div className="rubric-list">
        {rows.map(([name, count], i) => (
          <button
            key={i}
            onFocus={() => setHover(i)}
            onBlur={() => setHover(null)}
            onPointerEnter={() => setHover(i)}
            onPointerLeave={() => setHover(null)}
            onClick={() => setHover(i)}
            aria-label={name + ", " + count + ", " + percentage(count)}
          >
            <i style={{ backgroundColor: "var(--slice-" + i + ")" }} />
            <span>{name}</span>
            <b>{percentage(count)}</b>
          </button>
        ))}
      </div>
    </div>
  );
}

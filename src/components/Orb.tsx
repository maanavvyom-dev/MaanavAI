import React from "react";
import type { OrbState } from "../types";

export const ORB_CONFIG: Record<
  OrbState,
  { label: string; color: string; glow: string; secondary: string; scale: number }
> = {
  idle: {
    label: "Ready",
    color: "#06b6d4",
    secondary: "#38bdf8",
    glow: "rgba(6, 182, 212, 0.38)",
    scale: 1,
  },
  listening: {
    label: "Listening",
    color: "#a855f7",
    secondary: "#d8b4fe",
    glow: "rgba(168, 85, 247, 0.48)",
    scale: 1.07,
  },
  thinking: {
    label: "Thinking",
    color: "#f59e0b",
    secondary: "#fcd34d",
    glow: "rgba(245, 158, 11, 0.46)",
    scale: 0.96,
  },
  speaking: {
    label: "Speaking",
    color: "#3b82f6",
    secondary: "#93c5fd",
    glow: "rgba(59, 130, 246, 0.52)",
    scale: 1.08,
  },
};

interface OrbProps {
  state: OrbState;
  size?: "hero" | "compact";
  onClick?: () => void;
  showLabel?: boolean;
}

export const Orb: React.FC<OrbProps> = ({
  state,
  size = "hero",
  onClick,
  showLabel = true,
}) => {
  const cfg = ORB_CONFIG[state];
  const isHero = size === "hero";
  const boxSize = isHero ? "h-52 w-52" : "h-12 w-12";
  const coreSize = isHero ? "h-20 w-20" : "h-5 w-5";
  const sparkSize = isHero ? "h-5 w-5" : "h-1.5 w-1.5";

  return (
    <div className={`flex flex-col items-center ${isHero ? "gap-4" : "gap-0"}`}>
      <button
        type="button"
        onClick={onClick}
        aria-label={`Maanav orb status: ${cfg.label}`}
        title={
          state === "speaking"
            ? "Click to stop speaking"
            : state === "idle"
              ? "Click to talk"
              : cfg.label
        }
        className={`relative flex ${boxSize} items-center justify-center rounded-full border-0 bg-transparent p-0 transition-transform duration-500 ease-out focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-cyan-400 cursor-pointer`}
        style={{ transform: `scale(${cfg.scale})` }}
      >
        {/* Ambient breathing halo */}
        <div
          aria-hidden="true"
          className={`absolute ${isHero ? "inset-3" : "-inset-1"} rounded-full orb-breathe transition-all duration-700`}
          style={{
            background: `radial-gradient(circle, ${cfg.glow} 0%, transparent 72%)`,
            filter: isHero ? "blur(10px)" : "blur(4px)",
          }}
        />

        {/* Listening sonar waves */}
        {state === "listening" && isHero && (
          <>
            <div
              aria-hidden="true"
              className="absolute inset-6 rounded-full border orb-sonar"
              style={{ borderColor: cfg.color }}
            />
            <div
              aria-hidden="true"
              className="absolute inset-6 rounded-full border orb-sonar-delay"
              style={{ borderColor: cfg.secondary }}
            />
          </>
        )}

        {/* Outer dashed orbital ring */}
        <div
          aria-hidden="true"
          className={`absolute ${isHero ? "inset-3 border" : "inset-0.5 border"} rounded-full border-dashed opacity-45 transition-colors duration-500 ${
            state === "thinking" ? "orb-ring-cw-fast" : "orb-ring-cw"
          }`}
          style={{ borderColor: cfg.color }}
        />

        {/* Inner counter-rotating arc ring */}
        <div
          aria-hidden="true"
          className={`absolute ${isHero ? "inset-7 border" : "inset-1.5 border"} rounded-full border-t-transparent border-l-transparent opacity-70 transition-colors duration-500 ${
            state === "thinking" ? "orb-ring-ccw-fast" : "orb-ring-ccw"
          }`}
          style={{ borderColor: cfg.secondary }}
        />

        {/* Core glass sphere */}
        <div
          className={`relative z-10 flex ${coreSize} items-center justify-center rounded-full border border-white/20 bg-slate-950/90 backdrop-blur-md transition-all duration-500`}
          style={{
            boxShadow: isHero
              ? `0 0 36px ${cfg.glow}, inset 0 0 22px ${cfg.color}66`
              : `0 0 12px ${cfg.glow}, inset 0 0 8px ${cfg.color}88`,
          }}
        >
          {state === "speaking" ? (
            <div className={`flex items-center justify-center ${isHero ? "gap-1.5" : "gap-0.5"}`}>
              {[0.1, 0.32, 0.0, 0.24, 0.42].slice(0, isHero ? 5 : 3).map((delay, idx) => (
                <span
                  key={idx}
                  className={`voice-bar rounded-full ${isHero ? "w-1.5 h-8" : "w-0.5 h-2.5"}`}
                  style={{
                    backgroundColor: idx % 2 === 0 ? cfg.secondary : cfg.color,
                    animationDelay: `${delay}s`,
                  }}
                />
              ))}
            </div>
          ) : state === "thinking" ? (
            <div
              className={`${isHero ? "h-10 w-10 border-2" : "h-3 w-3 border"} rounded-full border-dashed orb-ring-cw-fast`}
              style={{ borderColor: cfg.secondary }}
            />
          ) : (
            <div
              className={`${sparkSize} rounded-full bg-white transition-all duration-500`}
              style={{
                boxShadow: isHero
                  ? `0 0 22px 8px ${cfg.color}`
                  : `0 0 8px 3px ${cfg.color}`,
              }}
            />
          )}
        </div>
      </button>

      {showLabel && isHero && (
        <div className="flex items-center gap-2 rounded-full border border-white/[0.08] bg-white/[0.03] px-3 py-1 text-[11px] font-medium tracking-[0.16em] uppercase text-slate-400 backdrop-blur-md">
          <span
            className="h-1.5 w-1.5 rounded-full transition-colors duration-300"
            style={{ backgroundColor: cfg.color, boxShadow: `0 0 8px ${cfg.color}` }}
          />
          <span>{cfg.label}</span>
        </div>
      )}
    </div>
  );
};

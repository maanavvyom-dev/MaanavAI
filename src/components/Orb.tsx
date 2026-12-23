import React from "react";
import type { OrbState } from "../types";

export const ORB_CONFIG: Record<
  OrbState,
  {
    label: string;
    color: string;
    secondary: string;
    rimGradient: string;
    caustic: string;
    pillClass: string;
    scale: number;
  }
> = {
  idle: {
    label: "Ready",
    color: "#1ea4db",
    secondary: "#38d1f5",
    rimGradient: "linear-gradient(135deg, #a7efff 0%, #38d1f5 28%, #0e4d7a 66%, #6b2f78 100%)",
    caustic: "rgba(30, 164, 219, 0.48)",
    pillClass: "lg-glass-cyan",
    scale: 1,
  },
  listening: {
    label: "Listening",
    color: "#8c3fd9",
    secondary: "#b94fe6",
    rimGradient: "linear-gradient(135deg, #87b5ff 0%, #2e4fe0 32%, #8c3fd9 68%, #f0a8ff 100%)",
    caustic: "rgba(140, 63, 217, 0.54)",
    pillClass: "lg-glass-violet",
    scale: 1.06,
  },
  thinking: {
    label: "Thinking",
    color: "#e0288d",
    secondary: "#f2993a",
    rimGradient: "linear-gradient(135deg, #ff85cc 0%, #e0288d 34%, #d94a48 64%, #f2993a 100%)",
    caustic: "rgba(224, 40, 141, 0.48)",
    pillClass: "lg-glass-jewel",
    scale: 0.96,
  },
  speaking: {
    label: "Speaking",
    color: "#1f8e68",
    secondary: "#2eb88b",
    rimGradient: "linear-gradient(135deg, #f2d57c 0%, #b89435 28%, #1f8e68 66%, #8ff0cb 100%)",
    caustic: "rgba(31, 142, 104, 0.5)",
    pillClass: "lg-glass-emerald",
    scale: 1.07,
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
  const boxSize = isHero ? "h-52 w-52" : "h-10 w-10";
  const lensSize = isHero ? "h-36 w-36" : "h-8 w-8";
  const coreSize = isHero ? "h-20 w-20" : "h-4 w-4";

  return (
    <div className={`flex flex-col items-center ${isHero ? "gap-5" : "gap-0"}`}>
      <div className="relative flex flex-col items-center">
        {/* Colored caustic light spill cast onto the matte studio gray canvas */}
        {isHero && (
          <div
            aria-hidden="true"
            className="pointer-events-none absolute -bottom-5 h-12 w-44 rounded-full blur-xl transition-all duration-700"
            style={{
              background: `radial-gradient(ellipse at center, ${cfg.caustic} 0%, transparent 72%)`,
            }}
          />
        )}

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
          className={`relative flex ${boxSize} items-center justify-center rounded-full border-0 bg-transparent p-0 transition-transform duration-500 ease-out focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-sky-500 cursor-pointer`}
          style={{ transform: `scale(${cfg.scale})` }}
        >
          {/* Outer diffused chromatic halo */}
          <div
            aria-hidden="true"
            className={`absolute ${isHero ? "inset-2" : "-inset-0.5"} rounded-full orb-breathe transition-all duration-700`}
            style={{
              background: `radial-gradient(circle, ${cfg.caustic} 0%, transparent 70%)`,
              filter: isHero ? "blur(14px)" : "blur(4px)",
            }}
          />

          {/* Listening sonar waves */}
          {state === "listening" && isHero && (
            <>
              <div
                aria-hidden="true"
                className="absolute inset-5 rounded-full border-2 orb-sonar"
                style={{ borderColor: cfg.color }}
              />
              <div
                aria-hidden="true"
                className="absolute inset-5 rounded-full border orb-sonar-delay"
                style={{ borderColor: cfg.secondary }}
              />
            </>
          )}

          {/* Outer optical acrylic lens ring */}
          <div
            aria-hidden="true"
            className={`absolute flex ${lensSize} items-center justify-center rounded-full transition-all duration-700`}
            style={{
              padding: isHero ? "6px" : "2.5px",
              background: cfg.rimGradient,
              boxShadow: isHero
                ? `0 20px 38px -10px rgba(9, 11, 16, 0.56), 0 12px 28px -8px ${cfg.caustic}, inset 0 2px 3px rgba(255,255,255,0.68)`
                : `0 6px 14px -4px rgba(9, 11, 16, 0.55), 0 4px 10px -4px ${cfg.caustic}, inset 0 1px 1px rgba(255,255,255,0.65)`,
            }}
          >
            {/* Dark smoked obsidian interior dome */}
            <div
              className="relative flex h-full w-full items-center justify-center overflow-hidden rounded-full"
              style={{
                background:
                  "radial-gradient(circle at 30% 24%, #2c3547 0%, #10141c 46%, #07090d 100%)",
                boxShadow: "inset 0 -8px 20px rgba(0,0,0,0.8), inset 0 2px 8px rgba(255,255,255,0.18)",
              }}
            >
              {/* Glossy liquid-glass specular crescent */}
              <div
                aria-hidden="true"
                className="pointer-events-none absolute top-[8%] left-[12%] h-[36%] w-[72%] -rotate-12 rounded-full opacity-55"
                style={{
                  background:
                    "linear-gradient(180deg, rgba(255,255,255,0.62) 0%, rgba(255,255,255,0.04) 100%)",
                }}
              />

              {/* Subtle gyroscopic orbital ring */}
              <div
                aria-hidden="true"
                className={`absolute ${isHero ? "inset-3 border" : "inset-0.5 border"} rounded-full border-dashed opacity-55 ${
                  state === "thinking" ? "orb-ring-cw-fast" : "orb-ring-cw"
                }`}
                style={{ borderColor: cfg.secondary }}
              />

              {/* Inner core element */}
              <div
                className={`relative z-10 flex ${coreSize} items-center justify-center rounded-full`}
                style={{
                  background: `radial-gradient(circle, ${cfg.caustic} 0%, transparent 74%)`,
                }}
              >
                {state === "speaking" ? (
                  <div className={`flex items-center justify-center ${isHero ? "gap-1.5" : "gap-0.5"}`}>
                    {[0.1, 0.32, 0.0, 0.24, 0.42]
                      .slice(0, isHero ? 5 : 3)
                      .map((delay, idx) => (
                        <span
                          key={idx}
                          className={`voice-bar rounded-full ${isHero ? "h-8 w-1.5" : "h-2.5 w-0.5"}`}
                          style={{
                            background: idx % 2 === 0 ? "#ffffff" : cfg.secondary,
                            boxShadow: `0 0 8px ${cfg.secondary}`,
                            animationDelay: `${delay}s`,
                          }}
                        />
                      ))}
                  </div>
                ) : state === "thinking" ? (
                  <div
                    className={`${isHero ? "h-10 w-10 border-2" : "h-2.5 w-2.5 border"} rounded-full border-t-white border-r-transparent orb-ring-ccw-fast`}
                    style={{ borderBottomColor: cfg.secondary, borderLeftColor: cfg.color }}
                  />
                ) : (
                  <div
                    className={`${isHero ? "h-4 w-4" : "h-1.5 w-1.5"} rounded-full bg-white`}
                    style={{
                      boxShadow: isHero
                        ? `0 0 22px 7px ${cfg.secondary}, 0 0 8px 2px #ffffff`
                        : `0 0 7px 2px ${cfg.secondary}`,
                    }}
                  />
                )}
              </div>
            </div>
          </div>

          {/* Outer hairline glass ring orbiting subtly */}
          {isHero && (
            <div
              aria-hidden="true"
              className={`absolute inset-1 rounded-full border border-white/25 opacity-65 ${
                state === "thinking" ? "orb-ring-ccw-fast" : "orb-ring-ccw"
              }`}
              style={{ borderTopColor: "transparent", borderLeftColor: cfg.secondary }}
            />
          )}
        </button>
      </div>

      {showLabel && isHero && (
        <div
          className={`lg-specular ${cfg.pillClass} flex items-center gap-2 rounded-full px-4 py-1.5 text-[11px] font-medium tracking-[0.16em] uppercase`}
        >
          <span
            className="h-1.5 w-1.5 rounded-full bg-white"
            style={{ boxShadow: `0 0 8px ${cfg.secondary}` }}
          />
          <span>{cfg.label}</span>
        </div>
      )}
    </div>
  );
};

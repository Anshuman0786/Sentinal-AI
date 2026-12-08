interface PixelLogoProps {
  size?: number;
  collapsed?: boolean;
  showTag?: boolean;
  animated?: boolean;
  className?: string;
}

/**
 * Custom 8-bit Pixel Shield / Visor logo mark + wordmark for SentinelAI.
 * Crisp at small and large sizes on both dark and light backgrounds.
 */
export function PixelLogo({
  size = 32,
  collapsed = false,
  showTag = true,
  animated = false,
  className = "",
}: PixelLogoProps) {
  return (
    <span className={`pixel-logo ${className}`.trim()}>
      <span
        className={`pixel-logo-mark ${animated ? "pixel-logo-mark--animated" : ""}`}
        style={{ width: size, height: size }}
        aria-hidden="true"
      >
        <svg
          width={size}
          height={size}
          viewBox="0 0 16 16"
          fill="none"
          xmlns="http://www.w3.org/2000/svg"
          shapeRendering="crispEdges"
        >
          {/* Outer pixel shield frame */}
          <rect x="2" y="1" width="12" height="2" fill="var(--accent-primary)" />
          <rect x="1" y="3" width="2" height="6" fill="var(--accent-primary)" />
          <rect x="13" y="3" width="2" height="6" fill="var(--accent-primary)" />
          <rect x="2" y="9" width="2" height="3" fill="var(--accent-primary)" />
          <rect x="12" y="9" width="2" height="3" fill="var(--accent-primary)" />
          <rect x="4" y="12" width="3" height="2" fill="var(--accent-primary)" />
          <rect x="9" y="12" width="3" height="2" fill="var(--accent-primary)" />
          <rect x="6" y="14" width="4" height="1" fill="var(--accent-secondary)" />

          {/* Visor interior */}
          <rect x="3" y="3" width="10" height="6" fill="var(--logo-visor-bg)" />
          <rect x="4" y="9" width="8" height="3" fill="var(--logo-visor-bg)" />
          <rect x="6" y="12" width="4" height="2" fill="var(--logo-visor-bg)" />

          {/* Crown pixel highlight */}
          <rect x="4" y="2" width="3" height="1" fill="var(--accent-secondary)" />
          <rect x="9" y="2" width="3" height="1" fill="var(--accent-primary-bright)" />

          {/* Dual cyber-blue sentinel eyes */}
          <rect
            className="pixel-logo-eye"
            x="5"
            y="5"
            width="2"
            height="2"
            fill="var(--accent-secondary)"
          />
          <rect
            className="pixel-logo-eye"
            x="9"
            y="5"
            width="2"
            height="2"
            fill="var(--accent-secondary)"
          />
          {/* Mouth / telemetry bar */}
          <rect x="6" y="9" width="4" height="1" fill="var(--accent-primary-bright)" />
        </svg>
      </span>

      {!collapsed && (
        <span className="pixel-logo-text-group">
          <span className="pixel-logo-wordmark">
            Sentinel<span className="pixel-logo-accent">AI</span>
          </span>
          {showTag && <span className="pixel-logo-tag">AIOps</span>}
        </span>
      )}
    </span>
  );
}

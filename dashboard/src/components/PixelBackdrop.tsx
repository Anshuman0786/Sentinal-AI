const PIXEL_PARTICLES = [
  { left: "7%", top: "18%", size: 4, delay: "0s", duration: "13s", tone: "purple" },
  { left: "16%", top: "72%", size: 3, delay: "2.2s", duration: "16s", tone: "blue" },
  { left: "26%", top: "36%", size: 3, delay: "4.5s", duration: "14s", tone: "purple" },
  { left: "38%", top: "82%", size: 4, delay: "1.4s", duration: "18s", tone: "blue" },
  { left: "51%", top: "14%", size: 3, delay: "3.1s", duration: "15s", tone: "purple" },
  { left: "63%", top: "64%", size: 4, delay: "5.2s", duration: "17s", tone: "blue" },
  { left: "74%", top: "28%", size: 3, delay: "0.8s", duration: "14s", tone: "purple" },
  { left: "83%", top: "78%", size: 4, delay: "2.8s", duration: "16s", tone: "purple" },
  { left: "92%", top: "42%", size: 3, delay: "4.1s", duration: "15s", tone: "blue" },
  { left: "44%", top: "48%", size: 3, delay: "6.0s", duration: "19s", tone: "blue" },
] as const;

/**
 * Lightweight ambient background layer: faint pixel grid, restrained dual-tone
 * ambient glows, and subtle CSS-animated pixel particles.
 */
export function PixelBackdrop() {
  return (
    <div className="pixel-backdrop" aria-hidden="true">
      <div className="pixel-backdrop-grid" />
      <div className="pixel-backdrop-glow pixel-backdrop-glow--purple" />
      <div className="pixel-backdrop-glow pixel-backdrop-glow--blue" />
      <div className="pixel-backdrop-particles">
        {PIXEL_PARTICLES.map((p, idx) => (
          <span
            key={idx}
            className={`pixel-particle pixel-particle--${p.tone}`}
            style={{
              left: p.left,
              top: p.top,
              width: `${p.size}px`,
              height: `${p.size}px`,
              animationDelay: p.delay,
              animationDuration: p.duration,
            }}
          />
        ))}
      </div>
    </div>
  );
}

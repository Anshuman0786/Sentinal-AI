import { Moon, Sun } from "lucide-react";
import { useTheme } from "../context/ThemeContext";

interface ThemeToggleProps {
  variant?: "topbar" | "sidebar";
  collapsed?: boolean;
}

export function ThemeToggle({
  variant = "topbar",
  collapsed = false,
}: ThemeToggleProps) {
  const { theme, toggleTheme } = useTheme();
  const isDark = theme === "dark";
  const nextLabel = isDark ? "Switch to Light Mode" : "Switch to Dark Mode";

  if (variant === "sidebar") {
    return (
      <button
        type="button"
        onClick={toggleTheme}
        className={`theme-toggle theme-toggle--sidebar ${
          collapsed ? "theme-toggle--collapsed" : ""
        }`}
        aria-label={nextLabel}
        title={nextLabel}
        aria-pressed={!isDark}
      >
        <span className="theme-toggle-icon" aria-hidden="true">
          {isDark ? <Moon size={16} /> : <Sun size={16} />}
        </span>
        {!collapsed && (
          <span className="theme-toggle-content">
            <span className="theme-toggle-title">Theme</span>
            <span className="theme-toggle-mode">{isDark ? "DARK" : "LIGHT"}</span>
          </span>
        )}
      </button>
    );
  }

  return (
    <button
      type="button"
      onClick={toggleTheme}
      className="theme-toggle theme-toggle--topbar"
      aria-label={nextLabel}
      title={nextLabel}
      aria-pressed={!isDark}
    >
      <span className="theme-toggle-icon" aria-hidden="true">
        {isDark ? <Moon size={15} /> : <Sun size={15} />}
      </span>
      <span className="theme-toggle-mode-label">{isDark ? "DARK" : "LIGHT"}</span>
    </button>
  );
}

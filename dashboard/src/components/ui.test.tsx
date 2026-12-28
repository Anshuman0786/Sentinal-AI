import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { LineChart } from "./LineChart";
import { ConfirmButton, DataState, Pagination } from "./ui";

describe("DataState", () => {
  it("shows a loading state, then an error with retry, then an explicit empty state", async () => {
    const retry = vi.fn();
    const { rerender } = render(
      <DataState loading error={null}>
        <p>content</p>
      </DataState>
    );
    expect(screen.getByRole("status")).toBeInTheDocument();
    expect(screen.queryByText("content")).not.toBeInTheDocument();

    rerender(
      <DataState loading={false} error="The service is temporarily unavailable" onRetry={retry}>
        <p>content</p>
      </DataState>
    );
    expect(screen.getByRole("alert")).toHaveTextContent("temporarily unavailable");
    await userEvent.click(screen.getByRole("button", { name: /retry/i }));
    expect(retry).toHaveBeenCalledOnce();

    rerender(
      <DataState loading={false} error={null} empty emptyTitle="No incidents" emptyBody="Nothing has been detected.">
        <p>content</p>
      </DataState>
    );
    expect(screen.getByText("No incidents")).toBeInTheDocument();
    expect(screen.queryByText("content")).not.toBeInTheDocument();
  });
});

describe("Pagination", () => {
  it("is hidden for a single page and moves by page size otherwise", async () => {
    const onChange = vi.fn();
    const { rerender, container } = render(<Pagination total={10} limit={20} offset={0} onChange={onChange} />);
    expect(container).toBeEmptyDOMElement();
    rerender(<Pagination total={45} limit={20} offset={20} onChange={onChange} />);
    expect(screen.getByText(/Page 2 of 3/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /next/i }));
    await userEvent.click(screen.getByRole("button", { name: /previous/i }));
    expect(onChange.mock.calls).toEqual([[40], [0]]);
  });
});

describe("ConfirmButton", () => {
  it("does nothing destructive until the dialog is confirmed, and closes on Escape", async () => {
    const onConfirm = vi.fn();
    render(<ConfirmButton label="Revoke key" message="This cannot be undone." onConfirm={onConfirm} />);
    await userEvent.click(screen.getByRole("button", { name: "Revoke key" }));
    expect(screen.getByRole("dialog")).toHaveTextContent("This cannot be undone.");
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(onConfirm).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole("button", { name: "Revoke key" }));
    await userEvent.click(screen.getByRole("button", { name: "Confirm" }));
    expect(onConfirm).toHaveBeenCalledOnce();
  });
});

describe("LineChart", () => {
  it("says so when there is no data instead of drawing a fake line", () => {
    render(<LineChart title="Error rate" series={[{ id: "e", label: "errors", points: [] }]} />);
    expect(screen.getByText(/No data in the selected time range/)).toBeInTheDocument();
    expect(screen.queryByRole("img")).not.toBeInTheDocument();
  });

  it("draws gaps for missing values rather than interpolating across them", () => {
    const points = [
      { t: "2026-01-01T00:00:00Z", v: 1 },
      { t: "2026-01-01T00:01:00Z", v: null },
      { t: "2026-01-01T00:02:00Z", v: 3 },
    ];
    const { container } = render(<LineChart title="Latency" series={[{ id: "l", label: "p95", points }]} />);
    const path = container.querySelector("path");
    expect(path?.getAttribute("d")?.match(/M/g)).toHaveLength(2); // two separate segments
  });
});

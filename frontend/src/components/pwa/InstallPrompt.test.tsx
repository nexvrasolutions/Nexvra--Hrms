// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { InstallPrompt } from "./InstallPrompt";

const IPHONE_SAFARI =
  "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1";
const DESKTOP_CHROME = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36";

function setUserAgent(value: string) {
  Object.defineProperty(window.navigator, "userAgent", { configurable: true, value });
}

function installEvent(outcome: "accepted" | "dismissed") {
  const event = new Event("beforeinstallprompt", { cancelable: true }) as Event & {
    prompt: () => Promise<void>;
    userChoice: Promise<{ outcome: "accepted" | "dismissed" }>;
  };
  event.prompt = vi.fn(async () => undefined);
  event.userChoice = Promise.resolve({ outcome });
  return event;
}

beforeEach(() => {
  window.localStorage.clear();
  setUserAgent(DESKTOP_CHROME);
});
afterEach(cleanup);

describe("install prompt", () => {
  it("stays hidden until the browser offers installation", () => {
    render(<InstallPrompt />);
    expect(screen.queryByTestId("install-prompt")).toBeNull();
  });

  it("offers install when beforeinstallprompt fires and installs on request", async () => {
    render(<InstallPrompt />);
    const event = installEvent("accepted");
    act(() => {
      window.dispatchEvent(event);
    });

    const prompt = screen.getByTestId("install-prompt");
    expect(prompt).toBeTruthy();
    // The browser's own mini-infobar must be suppressed in favour of this control.
    expect(event.defaultPrevented).toBe(true);

    await act(async () => {
      fireEvent.click(screen.getByTestId("install-prompt-accept"));
    });
    expect(event.prompt).toHaveBeenCalledTimes(1);
    expect(screen.queryByTestId("install-prompt")).toBeNull();
  });

  it("remembers “Not now” so the prompt does not nag", () => {
    render(<InstallPrompt />);
    act(() => {
      window.dispatchEvent(installEvent("accepted"));
    });
    fireEvent.click(screen.getByTestId("install-prompt-dismiss"));
    expect(screen.queryByTestId("install-prompt")).toBeNull();
    expect(Number(window.localStorage.getItem("nexvra.pwa.install-hint.v1"))).toBeGreaterThan(0);

    cleanup();
    render(<InstallPrompt />);
    expect(screen.queryByTestId("install-prompt")).toBeNull();
  });

  it("shows the Add to Home Screen steps on iOS Safari", () => {
    setUserAgent(IPHONE_SAFARI);
    render(<InstallPrompt />);
    expect(screen.getByTestId("install-prompt")).toBeTruthy();
    expect(screen.getByText(/Add to Home Screen/i)).toBeTruthy();
    // iOS has no programmatic install: only instructions, no Install button.
    expect(screen.queryByTestId("install-prompt-accept")).toBeNull();
  });

  it("stays out of the way when already running as an installed app", () => {
    Object.defineProperty(window, "matchMedia", {
      configurable: true,
      value: vi.fn().mockReturnValue({ matches: true, addEventListener: vi.fn(), removeEventListener: vi.fn() }),
    });
    render(<InstallPrompt />);
    act(() => {
      window.dispatchEvent(installEvent("accepted"));
    });
    expect(screen.queryByTestId("install-prompt")).toBeNull();
  });
});

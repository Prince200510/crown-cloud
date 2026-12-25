import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach, vi } from "vitest";
import { setCsrfToken } from "../src/api/client";

afterEach(() => {
  cleanup();
  setCsrfToken(null);
  window.localStorage.clear();
  window.sessionStorage.clear();
  document.documentElement.classList.remove("dark");
  vi.restoreAllMocks();
});

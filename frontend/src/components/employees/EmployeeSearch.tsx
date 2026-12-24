"use client";

import { Search } from "@/components/ui/icons";
import { useEffect, useId, useRef, useState } from "react";
import { Avatar, photoUrl } from "@/components/ui/Display";
import { Spinner } from "@/components/ui/States";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { toApiError, useDebounced } from "@/lib/hooks";
import type { Colleague, ColleagueSearch } from "@/lib/types";

const DEBOUNCE_MS = 250;

/**
 * Colleague autocomplete.
 *
 * Suggestions come from GET /api/employees/search/, which the backend restricts to the caller's
 * own department. Nothing here sends a department id: the restriction is the server's decision,
 * so a tampered request cannot widen it. The endpoint also caps results at 20 and returns only
 * identity fields (see backend/apps/employees/search.py).
 *
 * Used by the Employees screen and by the peer task-request form.
 */
export function EmployeeSearch({
  value,
  onChange,
  onSelect,
  label = "Search colleagues",
  placeholder = "Name, @username or Employee ID",
  disabled = false,
  className = "",
  autoFocus = false,
}: {
  value: string;
  onChange: (value: string) => void;
  onSelect: (employee: Colleague) => void;
  label?: string;
  placeholder?: string;
  disabled?: boolean;
  className?: string;
  autoFocus?: boolean;
}) {
  const { can } = useAuth();
  const allowed = can("employees.view_department", "employees.view_team", "employees.view_all");
  const debounced = useDebounced(value, DEBOUNCE_MS);
  const [results, setResults] = useState<Colleague[]>([]);
  const [loading, setLoading] = useState(false);
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const [error, setError] = useState<string | null>(null);
  const requestId = useRef(0);
  const container = useRef<HTMLDivElement>(null);
  const listId = useId();

  useEffect(() => {
    const query = debounced.trim();
    if (!allowed || query.length < 1) {
      requestId.current += 1; // ignore any in-flight reply for an older query
      setResults([]);
      setLoading(false);
      setError(null);
      return;
    }
    const ticket = ++requestId.current;
    setLoading(true);
    api<ColleagueSearch>("/api/employees/search/", { params: { q: query } })
      .then((payload) => {
        if (ticket !== requestId.current) return;
        setResults(payload.results);
        setActive(-1);
        setError(null);
      })
      .catch((e: unknown) => {
        if (ticket !== requestId.current) return;
        setResults([]);
        setError(toApiError(e).message);
      })
      .finally(() => {
        if (ticket === requestId.current) setLoading(false);
      });
  }, [debounced, allowed]);

  useEffect(() => {
    const onClickAway = (event: MouseEvent) => {
      if (container.current && !container.current.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", onClickAway);
    return () => document.removeEventListener("mousedown", onClickAway);
  }, []);

  function choose(employee: Colleague) {
    setOpen(false);
    setActive(-1);
    onSelect(employee);
  }

  function onKeyDown(event: React.KeyboardEvent<HTMLInputElement>) {
    if (event.key === "Escape") {
      setOpen(false);
      return;
    }
    if (!open || results.length === 0) return;
    if (event.key === "ArrowDown") {
      event.preventDefault();
      setActive((index) => (index + 1) % results.length);
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      setActive((index) => (index <= 0 ? results.length - 1 : index - 1));
    } else if (event.key === "Enter" && active >= 0) {
      event.preventDefault();
      choose(results[active]);
    }
  }

  const showList = open && !disabled && (loading || error !== null || results.length > 0 || debounced.trim().length > 0);

  return (
    <div ref={container} className={`relative ${className}`}>
      <Search className="pointer-events-none absolute left-3 top-1/2 h-[18px] w-[18px] -translate-y-1/2 text-on-surface-variant" />
      <input
        type="search"
        role="combobox"
        aria-label={label}
        aria-expanded={showList}
        aria-controls={listId}
        aria-autocomplete="list"
        aria-activedescendant={active >= 0 ? `${listId}-${active}` : undefined}
        placeholder={placeholder}
        autoComplete="off"
        autoFocus={autoFocus}
        disabled={disabled}
        value={value}
        onChange={(event) => {
          onChange(event.target.value);
          setOpen(true);
        }}
        onFocus={() => setOpen(true)}
        onKeyDown={onKeyDown}
        className="h-10 w-full rounded-lg border border-surface-container-high bg-surface-container-lowest pl-9 pr-9 text-body-md text-on-surface placeholder:text-on-surface-variant/70 focus:border-primary-container focus:outline-none"
      />
      {loading && (
        <span className="absolute right-3 top-1/2 -translate-y-1/2">
          <Spinner className="h-4 w-4" />
        </span>
      )}

      {showList && (
        <div
          id={listId}
          role="listbox"
          aria-label="Colleague suggestions"
          data-testid="employee-search-results"
          className="absolute z-30 mt-1 max-h-72 w-full overflow-y-auto rounded-lg border border-surface-container-high bg-surface-container shadow-xl"
        >
          {error ? (
            <p className="px-space-md py-space-sm text-body-sm text-error">{error}</p>
          ) : results.length === 0 ? (
            <p className="px-space-md py-space-sm text-body-sm text-on-surface-variant">
              {loading ? "Searching…" : "No colleagues found in your department."}
            </p>
          ) : (
            <ul>
              {results.map((employee, index) => {
                const photo = photoUrl(employee.id, employee.photo_version, employee.has_photo);
                return (
                  <li key={employee.id}>
                    <button
                      type="button"
                      id={`${listId}-${index}`}
                      role="option"
                      aria-selected={index === active}
                      data-testid="employee-search-option"
                      onMouseEnter={() => setActive(index)}
                      onClick={() => choose(employee)}
                      className={`flex w-full items-center gap-space-sm px-space-md py-space-sm text-left transition-colors ${
                        index === active ? "bg-surface-container-high" : "hover:bg-surface-container-low"
                      }`}
                    >
                      <Avatar name={employee.full_name} src={photo} size={28} />
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-body-md text-on-surface">{employee.full_name}</span>
                        <span className="block truncate font-code-mono text-code-mono text-on-surface-variant">
                          {employee.employee_code}
                          {employee.username ? ` · @${employee.username}` : ""}
                          {employee.designation ? ` · ${employee.designation.name}` : ""}
                        </span>
                      </span>
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}

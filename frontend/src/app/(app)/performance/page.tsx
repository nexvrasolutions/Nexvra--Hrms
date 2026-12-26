"use client";

import { useState } from "react";
import { RequirePermission } from "@/components/layout/AppShell";
import { BadgesPanel } from "@/components/performance/BadgesPanel";
import { MonthlyPanel } from "@/components/performance/MonthlyPanel";
import { OverviewPanel } from "@/components/performance/OverviewPanel";
import { PageHeader } from "@/components/ui/Display";
import { Tabs } from "@/components/ui/Overlay";
import { useAuth } from "@/lib/auth";

type Tab = "overview" | "monthly" | "badges";

function PerformanceContent() {
  const { can } = useAuth();
  const [tab, setTab] = useState<Tab>("overview");
  return (
    <>
      <PageHeader
        title="Employee performance"
        description={can("performance.view_all") ? "Company-wide attendance, tasks, overtime and results." : "You, your direct reports and the departments you head."}
      />
      <Tabs
        value={tab}
        onChange={setTab}
        tabs={[
          { value: "overview", label: "Dashboard" },
          { value: "monthly", label: "Monthly Employee Updates" },
          { value: "badges", label: "Badges and criteria" },
        ]}
      />
      {tab === "overview" && <OverviewPanel />}
      {tab === "monthly" && <MonthlyPanel />}
      {tab === "badges" && <BadgesPanel />}
    </>
  );
}

export default function PerformancePage() {
  return (
    <RequirePermission perms={["performance.view_team", "performance.view_all"]}>
      <PerformanceContent />
    </RequirePermission>
  );
}

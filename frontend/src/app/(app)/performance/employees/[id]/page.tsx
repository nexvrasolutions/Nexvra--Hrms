"use client";

import { useParams, useSearchParams } from "next/navigation";
import { Suspense } from "react";
import { EmployeeSheet } from "@/components/performance/EmployeeSheet";
import { Loading } from "@/components/ui/States";

/** The API answers 404 for anyone outside the viewer's scope; employees may open their own. */
function SheetContent() {
  const { id } = useParams<{ id: string }>();
  const params = useSearchParams();
  const year = Number(params.get("year"));
  const month = Number(params.get("month"));
  const initial = year >= 2000 && year <= 2100 && month >= 1 && month <= 12 ? { year, month } : undefined;
  return <EmployeeSheet key={id} employeeId={Number(id)} initial={initial} />;
}

export default function EmployeeSheetPage() {
  return (
    <Suspense fallback={<Loading />}>
      <SheetContent />
    </Suspense>
  );
}

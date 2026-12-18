"use client";

import { Suspense } from "react";
import { useSearchParams } from "next/navigation";
import SubscriptionsContent from "@/components/shared/SubscriptionsContent";

function MobileSubscriptionsInner() {
  const searchParams = useSearchParams();
  const pendingOnly = searchParams.get("status") === "pending";
  return (
    <SubscriptionsContent
      key={String(pendingOnly)}
      basePath="/m/portfolio"
      variant="mobile"
      initialPendingOnly={pendingOnly}
    />
  );
}

export default function MobileSubscriptionsPage() {
  return (
    <Suspense fallback={null}>
      <MobileSubscriptionsInner />
    </Suspense>
  );
}

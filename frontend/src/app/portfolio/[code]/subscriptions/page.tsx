"use client";

import { Suspense } from "react";
import { useSearchParams } from "next/navigation";
import MainLayout from "@/components/layout/MainLayout";
import SubscriptionsContent from "@/components/shared/SubscriptionsContent";

function SubscriptionsInner() {
  const searchParams = useSearchParams();
  const pendingOnly = searchParams.get("status") === "pending";
  return (
    <SubscriptionsContent
      key={String(pendingOnly)}
      basePath="/portfolio"
      variant="desktop"
      initialPendingOnly={pendingOnly}
    />
  );
}

export default function SubscriptionsPage() {
  return (
    <MainLayout>
      <Suspense fallback={null}>
        <SubscriptionsInner />
      </Suspense>
    </MainLayout>
  );
}

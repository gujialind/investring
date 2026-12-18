"use client";

import { Suspense } from "react";
import { useSearchParams } from "next/navigation";
import TradesContent from "@/components/shared/TradesContent";

/** #595 三级详情页预填参数（?product=<code>&market=<market>[&platform=][&trade_type=]）；#646 增 [&action=create] */
function MobileTradesInner() {
  const searchParams = useSearchParams();
  const product = searchParams.get("product");
  const market = searchParams.get("market");
  const platform = searchParams.get("platform");
  const tradeType = searchParams.get("trade_type");
  const action = searchParams.get("action");
  const pendingOnly = searchParams.get("status") === "pending";
  const initialProduct = product ? { code: product, market: market ?? "" } : undefined;
  return (
    // key 由预填值组成：initial* 是「一次性初值」契约，同路由仅 query 变化时
    // 不重挂载会把上一个产品的筛选留在页面上（#638 L2 Nit3）
    <TradesContent
      key={`${product}|${market}|${platform}|${tradeType}|${action}|${pendingOnly}`}
      basePath="/m/portfolio"
      variant="mobile"
      initialProduct={initialProduct}
      initialPlatform={platform ?? undefined}
      initialTradeType={tradeType ?? undefined}
      initialAction={action ?? undefined}
      initialPendingOnly={pendingOnly}
    />
  );
}

export default function MobileTradesPage() {
  return (
    <Suspense fallback={null}>
      <MobileTradesInner />
    </Suspense>
  );
}

"use client";

import { useEffect, useRef, useState } from "react";
import { AlertCircle, Loader2 } from "lucide-react";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import ProductCell from "@/components/shared/ProductCell";
import { useAssetClassifications } from "@/hooks/useAssetClassification";
import { useBatchSetProductTags } from "@/hooks/useProduct";
import { getErrorMessage } from "@/lib/api";
import { DIMENSION_LABELS, RULE_DIMENSIONS, getDimensionOptions } from "@/lib/dimensions";
import { useUIStore } from "@/stores/uiStore";
import type { Product, ProductTags } from "@/types/product";

const KEEP = "__keep__";
const CLEAR = "__clear__";
const DIMENSIONS = ["asset_class", ...RULE_DIMENSIONS] as const;
type Dimension = (typeof DIMENSIONS)[number];

interface BatchProductTagsDialogProps {
  products: Product[];
  listBusy: boolean;
  onClose: () => void;
  onFinished: () => void;
}

export default function BatchProductTagsDialog({ products, listBusy, onClose, onFinished }: BatchProductTagsDialogProps) {
  const [choices, setChoices] = useState<Partial<Record<Dimension, string>>>({});
  const [error, setError] = useState<string | null>(null);
  const active = useRef(true);
  const submitting = useRef(false);
  const submit = useBatchSetProductTags();
  const addToast = useUIStore((state) => state.addToast);
  const dictionary = useAssetClassifications();

  useEffect(() => {
    active.current = true;
    return () => { active.current = false; };
  }, []);

  const close = () => {
    active.current = false;
    onClose();
  };
  const tags: ProductTags = {};
  for (const dimension of DIMENSIONS) {
    const choice = choices[dimension];
    if (choice && choice !== KEEP) tags[`${dimension}_code`] = choice === CLEAR ? null : choice;
  }
  const fields = Object.keys(tags) as (keyof ProductTags)[];
  const hasChanges = products.some((product) => fields.some((field) => (product[field] ?? null) !== tags[field]));
  const blocked = listBusy || dictionary.isPending || dictionary.isFetching || dictionary.isError ||
    submit.isPending || products.length === 0 || products.length > 50 ||
    products.some((product) => ["CASH", "IN_TRANSIT"].includes(product.product_type)) || !hasChanges;

  const handleSubmit = async () => {
    if (blocked || submitting.current) return;
    submitting.current = true;
    setError(null);
    try {
      const result = await submit.mutateAsync({
        products: products.map((product) => ({ code: product.code, market: product.market ?? "" })),
        tags,
      });
      if (!active.current) return;
      addToast({
        type: "success",
        title: "分类修改完成",
        message: `已更新 ${result.updated_count} 只，未变化 ${result.unchanged_count} 只。${result.message}`,
      });
      onFinished();
      close();
    } catch (failure) {
      if (active.current) setError(getErrorMessage(failure, "分类修改失败，请稍后重试"));
    } finally {
      submitting.current = false;
    }
  };

  return (
    <Dialog open onOpenChange={(open) => { if (!open) close(); }}>
      <DialogContent data-testid="batch-tags-dialog">
        <DialogHeader>
          <DialogTitle>批量修改分类</DialogTitle>
          <DialogDescription>
            已选 {products.length} 只产品。仅修改明确选择的维度；任一产品校验失败，整批不修改。
          </DialogDescription>
        </DialogHeader>
        <details data-testid="batch-tags-preview" className="rounded-md border p-3 text-sm">
          <summary className="cursor-pointer">查看已选产品（{products.length}）</summary>
          <div className="mt-3 space-y-3">
            {products.map((product) => (
              <div key={`${product.code}|${product.market ?? ""}`}>
                <ProductCell code={product.code} name={product.name} market={product.market} displayCode={product.display_code} inactive={!product.is_active} />
              </div>
            ))}
          </div>
        </details>
        {dictionary.isError && (
          <Alert variant="destructive">
            <AlertCircle className="h-4 w-4" />
            <AlertDescription>
              {getErrorMessage(dictionary.error, "分类字典加载失败")}
              <Button variant="outline" size="sm" onClick={() => dictionary.refetch()} disabled={dictionary.isFetching}>重试</Button>
            </AlertDescription>
          </Alert>
        )}
        <div className="grid gap-3">
          {DIMENSIONS.map((dimension) => (
            <div key={dimension} className="space-y-1.5">
              <Label htmlFor={`batch-tags-${dimension}`}>{DIMENSION_LABELS[dimension]}</Label>
              <Select
                value={choices[dimension] ?? KEEP}
                onValueChange={(value) => setChoices((previous) => ({ ...previous, [dimension]: value }))}
                disabled={submit.isPending || dictionary.isPending || dictionary.isError}
              >
                <SelectTrigger id={`batch-tags-${dimension}`} data-testid={`batch-tags-${dimension}`}>
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value={KEEP}>保持不变</SelectItem>
                  <SelectItem value={CLEAR}>清空该维度</SelectItem>
                  {getDimensionOptions(dictionary.data?.items ?? [], dimension).map((item) => (
                    <SelectItem key={item.code} value={item.code}>{item.name}</SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          ))}
        </div>
        <p className="text-xs leading-4.5 text-muted-foreground">
          仅展示启用的新值，不代表这些值适用于所有已选产品。系统将按每只产品最终合并后的大类和分类规则校验；切换大类不会自动清空其他维度，需要时请明确选择清空或设值。
        </p>
        {listBusy && <Alert><AlertDescription>列表正在更新或读取失败，暂不可提交；请等待更新完成或关闭弹窗重试列表。</AlertDescription></Alert>}
        {error && (
          <Alert variant="destructive" data-testid="batch-tags-error">
            <AlertCircle className="h-4 w-4" />
            <AlertDescription className="break-words">{error}</AlertDescription>
          </Alert>
        )}
        <DialogFooter>
          <Button variant="outline" onClick={close}>取消</Button>
          <Button onClick={handleSubmit} disabled={blocked} data-testid="batch-tags-submit">
            {submit.isPending && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
            提交分类修改
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

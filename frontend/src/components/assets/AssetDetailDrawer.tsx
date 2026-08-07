import { Link } from 'react-router-dom';
import { ArrowDownToLine, ArrowUpFromLine, FileText, Network } from 'lucide-react';
import {
  Sheet,
  SheetBody,
  SheetContent,
  SheetHeader,
  SheetTitle,
  SheetDescription,
} from '@/components/ui/sheet';
import { Badge } from '@/components/ui/badge';
import { buttonVariants } from '@/components/ui/button';
import { Separator } from '@/components/ui/separator';
import { Skeleton } from '@/components/ui/skeleton';
import { AssetTypeIcon } from '@/components/shared/AssetTypeIcon';
import { ErrorState } from '@/components/shared/ErrorState';
import { useAsset } from '@/hooks/queries';
import { CRITICALITY_META, assetTypeMeta } from '@/lib/constants';
import { formatNumber } from '@/lib/utils';

interface AssetDetailDrawerProps {
  assetId: string | null;
  onOpenChange: (open: boolean) => void;
}

/**
 * Side panel showing a single asset's full metadata, blast-radius counts and
 * the change reports it has appeared in. Reuses `ui/sheet` per the contract
 * rather than a second dialog implementation.
 */
export function AssetDetailDrawer({ assetId, onOpenChange }: AssetDetailDrawerProps): JSX.Element {
  const open = Boolean(assetId);
  const { data, isPending, isError, error, refetch } = useAsset(assetId);

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent side="right" className="w-[26rem]">
        {isPending ? (
          <>
            <SheetHeader>
              <SheetTitle>Loading asset…</SheetTitle>
              <SheetDescription>Fetching metadata and lineage counts.</SheetDescription>
            </SheetHeader>
            <SheetBody className="space-y-3">
              <Skeleton className="h-6 w-2/3" />
              <Skeleton className="h-20 w-full" />
              <Skeleton className="h-20 w-full" />
            </SheetBody>
          </>
        ) : isError ? (
          <>
            <SheetHeader>
              <SheetTitle>Asset unavailable</SheetTitle>
            </SheetHeader>
            <SheetBody>
              <ErrorState error={error} onRetry={() => void refetch()} />
            </SheetBody>
          </>
        ) : data ? (
          <>
            <SheetHeader>
              <SheetTitle className="flex items-center gap-2 text-base">
                <AssetTypeIcon type={data.node.asset_type} boxed />
                <span className="truncate">{data.node.name}</span>
              </SheetTitle>
              <SheetDescription className="font-mono">{data.node.id}</SheetDescription>
            </SheetHeader>

            <SheetBody className="space-y-5">
              <div className="flex flex-wrap items-center gap-1.5">
                <Badge size="sm">{assetTypeMeta(data.node.asset_type).label}</Badge>
                {(() => {
                  const criticality = CRITICALITY_META[data.node.criticality];
                  return (
                    <Badge size="sm" className={`${criticality.bg} ${criticality.text} ${criticality.border}`}>
                      {criticality.label}
                    </Badge>
                  );
                })()}
                {data.node.domain ? <Badge variant="outline" size="sm">{data.node.domain}</Badge> : null}
              </div>

              {data.node.description ? (
                <p className="text-sm leading-relaxed text-muted-foreground">{data.node.description}</p>
              ) : null}

              <dl className="grid grid-cols-2 gap-3 text-xs">
                <div>
                  <dt className="text-subtle">Owner</dt>
                  <dd className="mt-0.5 truncate text-foreground" title={data.node.owner ?? undefined}>
                    {data.node.owner ?? '—'}
                  </dd>
                </div>
                <div>
                  <dt className="text-subtle">Domain</dt>
                  <dd className="mt-0.5 text-foreground">{data.node.domain ?? '—'}</dd>
                </div>
              </dl>

              <Separator />

              <div className="grid grid-cols-2 gap-3">
                <div className="rounded-lg border border-border p-3">
                  <div className="flex items-center gap-1.5 text-2xs font-medium uppercase tracking-wide text-subtle">
                    <ArrowUpFromLine className="size-3.5" aria-hidden="true" />
                    Upstream
                  </div>
                  <p className="mt-1 text-xl font-semibold text-foreground">
                    {formatNumber(data.upstream_count)}
                  </p>
                </div>
                <div className="rounded-lg border border-border p-3">
                  <div className="flex items-center gap-1.5 text-2xs font-medium uppercase tracking-wide text-subtle">
                    <ArrowDownToLine className="size-3.5" aria-hidden="true" />
                    Downstream
                  </div>
                  <p className="mt-1 text-xl font-semibold text-foreground">
                    {formatNumber(data.downstream_count)}
                  </p>
                </div>
              </div>

              {data.node.columns.length > 0 ? (
                <div>
                  <p className="mb-1.5 text-2xs font-semibold uppercase tracking-wide text-subtle">
                    Columns ({data.node.columns.length})
                  </p>
                  <div className="flex flex-wrap gap-1">
                    {data.node.columns.map((column) => (
                      <Badge key={column} variant="outline" size="sm">
                        {column}
                      </Badge>
                    ))}
                  </div>
                </div>
              ) : null}

              {Object.keys(data.node.metadata).length > 0 ? (
                <div>
                  <p className="mb-1.5 text-2xs font-semibold uppercase tracking-wide text-subtle">
                    Metadata
                  </p>
                  <dl className="space-y-1 text-xs">
                    {Object.entries(data.node.metadata).map(([key, value]) => (
                      <div key={key} className="flex items-start justify-between gap-3">
                        <dt className="shrink-0 text-subtle">{key}</dt>
                        <dd className="truncate text-right text-foreground">{String(value)}</dd>
                      </div>
                    ))}
                  </dl>
                </div>
              ) : null}

              <Separator />

              <div>
                <p className="mb-1.5 flex items-center gap-1.5 text-2xs font-semibold uppercase tracking-wide text-subtle">
                  <FileText className="size-3.5" aria-hidden="true" />
                  Related change reports
                </p>
                {data.related_report_ids.length === 0 ? (
                  <p className="text-xs text-muted-foreground">
                    No change reports currently reference this asset.
                  </p>
                ) : (
                  <div className="flex flex-col gap-1.5">
                    {data.related_report_ids.map((reportId) => (
                      <Link
                        key={reportId}
                        to={`/change-report/${encodeURIComponent(reportId)}`}
                        className={buttonVariants({ variant: 'secondary', size: 'sm', className: 'justify-start' })}
                      >
                        {reportId}
                      </Link>
                    ))}
                  </div>
                )}
              </div>

              <Link
                to={`/lineage?node=${encodeURIComponent(data.node.id)}`}
                className={buttonVariants({ variant: 'outline', size: 'sm', className: 'w-full' })}
              >
                <Network aria-hidden="true" />
                View in lineage graph
              </Link>
            </SheetBody>
          </>
        ) : null}
      </SheetContent>
    </Sheet>
  );
}

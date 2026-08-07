import { ChevronRight } from 'lucide-react';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { Badge } from '@/components/ui/badge';
import { AssetTypeIcon } from '@/components/shared/AssetTypeIcon';
import { Skeleton } from '@/components/ui/skeleton';
import { CRITICALITY_META, assetTypeMeta } from '@/lib/constants';
import { cn } from '@/lib/utils';
import type { LineageNode } from '@/types/api';

interface AssetsTableProps {
  items: LineageNode[];
  isLoading: boolean;
  selectedId?: string | null;
  onSelect: (assetId: string) => void;
}

export function AssetsTable({ items, isLoading, selectedId, onSelect }: AssetsTableProps): JSX.Element {
  return (
    <Table caption="Data assets">
      <TableHeader>
        <TableRow>
          <TableHead>Name</TableHead>
          <TableHead>Type</TableHead>
          <TableHead>Criticality</TableHead>
          <TableHead>Domain</TableHead>
          <TableHead>Owner</TableHead>
          <TableHead className="text-right">
            <span className="sr-only">View</span>
          </TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {isLoading
          ? Array.from({ length: 8 }, (_, index) => (
              <TableRow key={index}>
                <TableCell colSpan={6}>
                  <Skeleton className="h-8 w-full" />
                </TableCell>
              </TableRow>
            ))
          : items.map((asset) => {
              const criticality = CRITICALITY_META[asset.criticality];
              const meta = assetTypeMeta(asset.asset_type);
              return (
                <TableRow
                  key={asset.id}
                  interactive
                  aria-selected={selectedId === asset.id}
                  className={cn(selectedId === asset.id && 'bg-surface-muted')}
                  onClick={() => onSelect(asset.id)}
                  tabIndex={0}
                  onKeyDown={(event) => {
                    if (event.key === 'Enter' || event.key === ' ') {
                      event.preventDefault();
                      onSelect(asset.id);
                    }
                  }}
                >
                  <TableCell>
                    <div className="min-w-0">
                      <p className="truncate font-medium text-foreground">{asset.name}</p>
                      <p className="truncate text-2xs text-subtle">{asset.id}</p>
                    </div>
                  </TableCell>
                  <TableCell>
                    <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
                      <AssetTypeIcon type={asset.asset_type} />
                      {meta.label}
                    </span>
                  </TableCell>
                  <TableCell>
                    <Badge
                      size="sm"
                      className={cn(criticality.bg, criticality.text, criticality.border)}
                    >
                      {criticality.label}
                    </Badge>
                  </TableCell>
                  <TableCell className="text-muted-foreground">{asset.domain ?? '—'}</TableCell>
                  <TableCell className="max-w-[14rem] truncate text-muted-foreground" title={asset.owner ?? undefined}>
                    {asset.owner ?? '—'}
                  </TableCell>
                  <TableCell className="text-right">
                    <ChevronRight className="ml-auto size-4 text-subtle" aria-hidden="true" />
                  </TableCell>
                </TableRow>
              );
            })}
      </TableBody>
    </Table>
  );
}

import { memo } from 'react';
import { Handle, Position, type NodeProps } from 'reactflow';

import { AssetTypeIcon } from '@/components/shared/AssetTypeIcon';
import { ASSET_TYPE_META, CRITICALITY_META } from '@/lib/constants';
import { cn } from '@/lib/utils';
import type { LineageNode } from '@/types/api';

export interface AssetNodeData {
  node: LineageNode;
  /** Faded because another node's downstream subtree is being highlighted. */
  dimmed: boolean;
  /** The node the user clicked. */
  isRoot: boolean;
  /** Inside the highlighted downstream subtree. */
  inSubtree: boolean;
  /** Matches the active search term. */
  isSearchMatch: boolean;
  /**
   * In the blast radius of the most recent schema change.
   *
   * The graph materialises the live baseline, so an edit to a draft never adds
   * or removes a node. What it changes is which of these existing nodes would
   * break -- this flag is how that becomes visible.
   */
  isImpacted: boolean;
  /** Hops from the highlighted root, when known. */
  depth?: number;
  /**
   * Greyed out because the ER view is on and this asset is not something an
   * entity-relationship diagram could represent.
   *
   * An ER diagram covers tables and their declared foreign keys. It cannot
   * hold a dashboard, a model, an API or a contract, which is why a rename
   * with no foreign key attached looks harmless on one and reaches 36 assets
   * here. The toggle makes that difference something you can see rather than
   * something you have to be told.
   */
  outsideErScope?: boolean;
}

export const ASSET_NODE_WIDTH = 232;
export const ASSET_NODE_HEIGHT = 76;

/**
 * Custom React Flow node for a lineage asset.
 *
 * Identity is carried by the icon + type label (never colour alone); the type
 * hue is a thin left rail and icon tint, and the criticality tier rides as a
 * labelled dot so tier_1 assets are findable at a glance.
 */
function AssetNodeComponent({ data }: NodeProps<AssetNodeData>) {
  const {
    node,
    dimmed,
    isRoot,
    inSubtree,
    isSearchMatch,
    isImpacted,
    outsideErScope,
    depth,
  } = data;
  const typeMeta = ASSET_TYPE_META[node.asset_type];
  const criticalityMeta = CRITICALITY_META[node.criticality];
  const accent = typeMeta?.hex ?? '#0B3D91';

  return (
    <div
      className={cn(
        'group relative flex items-center gap-3 rounded-lg border bg-white pl-3 pr-3 py-2.5 shadow-sm transition-all duration-200',
        'dark:bg-slate-900',
        outsideErScope && 'opacity-15 grayscale',
        dimmed && !isImpacted
          ? 'border-slate-200 opacity-25 dark:border-slate-800'
          : 'border-slate-200 dark:border-slate-700',
        inSubtree && !isRoot && 'border-slate-300 shadow-md dark:border-slate-600',
        isRoot && 'ring-2 ring-offset-2 ring-offset-transparent shadow-lg',
        isSearchMatch && !isRoot && 'ring-2 ring-amber-400 ring-offset-1',
        isImpacted && !isRoot && 'ring-2 ring-red-500 ring-offset-1 shadow-md',
      )}
      style={{
        width: ASSET_NODE_WIDTH,
        minHeight: ASSET_NODE_HEIGHT,
        borderLeft: `4px solid ${accent}`,
        ...(isRoot ? { boxShadow: `0 0 0 2px ${accent}` } : {}),
      }}
    >
      <Handle
        type="target"
        position={Position.Left}
        className="!h-2 !w-2 !border-0 !bg-slate-300 dark:!bg-slate-600"
        isConnectable={false}
      />

      <span
        className="flex h-8 w-8 shrink-0 items-center justify-center rounded-md"
        style={{ backgroundColor: `${accent}1A`, color: accent }}
        aria-hidden="true"
      >
        <AssetTypeIcon type={node.asset_type} className="h-4 w-4" />
      </span>

      <span className="min-w-0 flex-1">
        <span
          className="block truncate text-sm font-semibold text-slate-900 dark:text-slate-100"
          title={node.name}
        >
          {node.name}
        </span>
        <span className="mt-0.5 flex items-center gap-1.5 text-[11px] leading-none text-slate-500 dark:text-slate-400">
          <span className="uppercase tracking-wide">{typeMeta?.label ?? node.asset_type}</span>
          <span aria-hidden="true">·</span>
          <span className="inline-flex items-center gap-1">
            <span
              className="inline-block h-1.5 w-1.5 rounded-full"
              style={{ backgroundColor: criticalityMeta?.hex ?? '#94A3B8' }}
              aria-hidden="true"
            />
            {criticalityMeta?.label ?? node.criticality}
          </span>
        </span>
      </span>

      {typeof depth === 'number' && depth > 0 && !dimmed ? (
        <span
          className="shrink-0 rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-medium tabular-nums text-slate-600 dark:bg-slate-800 dark:text-slate-300"
          title={`${depth} hop${depth === 1 ? '' : 's'} downstream`}
        >
          +{depth}
        </span>
      ) : null}

      <Handle
        type="source"
        position={Position.Right}
        className="!h-2 !w-2 !border-0 !bg-slate-300 dark:!bg-slate-600"
        isConnectable={false}
      />
    </div>
  );
}

export const AssetNode = memo(AssetNodeComponent);
AssetNode.displayName = 'AssetNode';

export default AssetNode;

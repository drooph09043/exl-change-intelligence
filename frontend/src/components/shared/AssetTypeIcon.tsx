import { assetTypeMeta } from '@/lib/constants';
import { cn } from '@/lib/utils';
import type { AssetType } from '@/types/api';

export interface AssetTypeIconProps {
  type: AssetType;
  className?: string;
  /** Tint the glyph with the asset type's categorical hue. */
  colored?: boolean;
  /** Render inside a soft rounded tile — used in list rows and detail headers. */
  boxed?: boolean;
}

/**
 * Identity glyph for an asset type. The icon is the *shape* channel that backs
 * up the categorical hue, so an asset type is never signalled by colour alone.
 */
export function AssetTypeIcon({
  type,
  className,
  colored = true,
  boxed = false,
}: AssetTypeIconProps): JSX.Element {
  const meta = assetTypeMeta(type);
  const Icon = meta.icon;

  const glyph = (
    <Icon
      aria-hidden="true"
      className={cn('size-4 shrink-0', className)}
      style={colored ? { color: meta.color } : undefined}
    />
  );

  if (!boxed) {
    return (
      <>
        {glyph}
        <span className="sr-only">{meta.label}</span>
      </>
    );
  }

  return (
    <span
      className="inline-flex size-8 shrink-0 items-center justify-center rounded-md border border-border bg-surface-muted"
      title={meta.label}
    >
      {glyph}
      <span className="sr-only">{meta.label}</span>
    </span>
  );
}

import { Link } from 'react-router-dom';
import { AssetTypeIcon } from '@/components/shared/AssetTypeIcon';
import { Tooltip } from '@/components/ui/tooltip';
import type { ChatCitation } from '@/types/api';

interface CitationChipProps {
  citation: ChatCitation;
}

/**
 * A grounded reference the chat agent used to answer — links straight to the
 * asset in the Assets catalog (which opens its detail drawer via `?asset=`).
 */
export function CitationChip({ citation }: CitationChipProps): JSX.Element {
  return (
    <Tooltip content={citation.reason || `Referenced ${citation.name}`}>
      <Link
        to={`/assets?asset=${encodeURIComponent(citation.asset_id)}`}
        className="inline-flex items-center gap-1.5 rounded-full border border-border-strong bg-surface px-2 py-1 text-2xs font-medium text-muted-foreground transition-colors hover:border-primary/40 hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        <AssetTypeIcon type={citation.asset_type} className="size-3.5" />
        <span className="max-w-[10rem] truncate">{citation.name}</span>
      </Link>
    </Tooltip>
  );
}

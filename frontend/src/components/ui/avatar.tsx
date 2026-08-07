import { cn, initials } from '@/lib/utils';

export interface AvatarProps {
  name: string;
  /** Any CSS colour; falls back to the brand primary. */
  color?: string;
  size?: 'sm' | 'md' | 'lg';
  className?: string;
}

const SIZES: Record<NonNullable<AvatarProps['size']>, string> = {
  sm: 'h-6 w-6 text-2xs',
  md: 'h-8 w-8 text-xs',
  lg: 'h-10 w-10 text-sm',
};

export function Avatar({ name, color, size = 'md', className }: AvatarProps): JSX.Element {
  return (
    <span
      className={cn(
        'inline-flex select-none items-center justify-center rounded-full font-semibold text-white ring-1 ring-inset ring-black/10',
        SIZES[size],
        className,
      )}
      style={{ backgroundColor: color || 'rgb(var(--exl-primary))' }}
      title={name}
    >
      <span aria-hidden="true">{initials(name)}</span>
      <span className="sr-only">{name}</span>
    </span>
  );
}

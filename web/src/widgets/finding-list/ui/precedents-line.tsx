/** @jsxRuntime automatic */

/**
 * The one line above the list while the run has no precedents yet (`PREC-WEB`, plan-v5 section 7; `FORK-L3`): «Прецеденты считаются и появятся
 * через несколько минут», or why they will not come that soon (a failed pass, the vectors paused).
 *
 * One line for the whole run and never a mark on each row: a «Недоступно» on every row is a concept repeated a hundred times.
 */

import type { RunPrecedents } from '@/shared/api';
import { precedentsUnavailableLine } from '@/entities/decision-memory';

export function PrecedentsLine({ passState, vectorsPaused }: { readonly passState: RunPrecedents['pass_state']; readonly vectorsPaused: boolean }) {
  return (
    <p className="am-note" data-precedents-line="" role="status">
      {precedentsUnavailableLine(passState, vectorsPaused)}
    </p>
  );
}

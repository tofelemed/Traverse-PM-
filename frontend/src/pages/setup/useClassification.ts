import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { proposeCriticality } from "../../api/registry";
import type { ConsequenceAnswers, CriticalityBasis } from "../../api/types";
import { CONSEQUENCES } from "../../app/criticality";

export const CLASS_LABEL: Record<string, string> = {
  A: "A, critical",
  B: "B, important",
  C: "C, other",
};
const UNANSWERED: ConsequenceAnswers = {
  safety: null,
  environment: null,
  production: null,
  repair_cost: null,
  spare_installed: null,
};

/**
 * The criticality of a form that adds or changes equipment. The class follows from the
 * consequences as they are answered; whoever decides on another one gives the reason.
 */
interface Classified {
  criticality: string | null;
  criticality_basis?: CriticalityBasis | null;
}

const answersOf = (stored: CriticalityBasis | null | undefined): ConsequenceAnswers => ({
  ...UNANSWERED,
  ...(stored && {
    safety: stored.safety,
    environment: stored.environment,
    production: stored.production,
    repair_cost: stored.repair_cost,
    spare_installed: stored.spare_installed,
  }),
});

export function useClassification(start: Classified | null, unanswered = "") {
  const stored = start?.criticality_basis;
  const [answers, setAnswers] = useState(() => answersOf(stored));
  const [chosen, setChosen] = useState(start?.criticality ?? unanswered);
  const [own, setOwn] = useState(!!stored?.proposed && stored.proposed !== start?.criticality);
  const [reason, setReason] = useState(stored?.reason ?? "");
  const answered = CONSEQUENCES.some(([key]) => answers[key]);
  const proposal = useQuery({
    queryKey: ["criticality-proposal", answers],
    queryFn: ({ signal }) => proposeCriticality(answers, signal),
    enabled: answered,
    staleTime: Infinity,
    placeholderData: keepPreviousData,
  });
  const proposed = answered ? (proposal.data?.criticality ?? null) : null;
  const criticality = own || !proposed ? chosen : proposed;
  const differs = !!proposed && !!criticality && criticality !== proposed;
  const ownReason = differs ? reason.trim() : null;
  return {
    /** Whether saving it changes what the equipment has. */
    differsFrom: (asset: Classified) =>
      (criticality || null) !== asset.criticality ||
      ownReason !== (asset.criticality_basis?.reason ?? null) ||
      JSON.stringify(answers) !== JSON.stringify(answersOf(asset.criticality_basis)),
    answers,
    setAnswers,
    criticality,
    choose: (value: string) => {
      setChosen(value);
      setOwn(!!proposed && value !== proposed);
    },
    proposed,
    proposal,
    differs,
    reason,
    setReason,
    /** Whether the form can be saved: the class is known, and its reason where it needs one. */
    ready: !(answered && proposal.isFetching) && !(differs && !reason.trim()),
    fields: {
      criticality: criticality || null,
      criticality_basis: answered || answers.spare_installed !== null ? answers : null,
      criticality_reason: ownReason,
    },
    label: CLASS_LABEL[criticality] ?? "Not set",
  };
}

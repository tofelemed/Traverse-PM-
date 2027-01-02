import { useMutation, useQueryClient } from "@tanstack/react-query";

import { errorMessages } from "../../api/client";
import { type FailureMode, saveMode } from "../../api/diagnostics";
import { useAnnounce } from "../../app/liveContext";
import { useSeen } from "../../app/seen";
import { Dialog } from "../../components/ui";
import { ModeContent } from "./ModeContent";

/** One version of a failure mode as it was; saved again, it is the next version. */
export function ModeVersionDialog({
  version: v,
  current,
  may,
  roleName,
  onClose,
}: {
  version: FailureMode;
  current: FailureMode;
  may: boolean;
  roleName: (code: string) => string;
  onClose: () => void;
}) {
  const client = useQueryClient();
  const announce = useAnnounce();
  const { seen, onError } = useSeen(current.version);
  const restore = useMutation({
    mutationFn: () =>
      saveMode({
        asset_type: v.asset_type,
        code: v.code,
        name: v.name,
        iso_code: v.iso_code,
        description: v.description,
        symptoms: v.symptoms,
        tasks: v.tasks,
        comment: `Version ${v.version} restored`,
        seen,
      }),
    onError,
    onSuccess: async (saved) => {
      await client.invalidateQueries({ queryKey: ["library"] });
      announce(`${saved.name} saved as version ${saved.version}`);
      onClose();
    },
  });
  const old = v.version !== current.version || !!current.retired_at;
  const about = [v.iso_code && `ISO 14224 ${v.iso_code}`, v.description].filter(Boolean).join(". ");
  return (
    <Dialog
      open
      wide
      onOpenChange={(o) => !o && onClose()}
      title={`${v.name}, version ${v.version}`}
      problems={restore.isError ? errorMessages(restore.error) : []}
      footer={
        <>
          <button className="btn btn-s" type="button" onClick={onClose}>
            Close
          </button>
          {may && old && (
            <button
              className="btn btn-p"
              type="button"
              disabled={restore.isPending}
              onClick={() => restore.mutate()}
            >
              Restore this version
            </button>
          )}
        </>
      }
    >
      {about && <p className="s13">{about}</p>}
      <ModeContent mode={v} roleName={roleName} />
    </Dialog>
  );
}

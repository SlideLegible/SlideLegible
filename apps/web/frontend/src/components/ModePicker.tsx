import { useId } from "react";
import type { Capabilities, PolicyName } from "../api";
import { useI18n } from "../i18n";

const POLICIES: PolicyName[] = ["comfortable", "projector", "strict_aaa"];

export const allowsSoften = (caps: Capabilities | null | undefined, policy: PolicyName) =>
  caps?.policies.find((p) => p.name === policy)?.allow_soften ?? policy !== "strict_aaa";

interface Props {
  caps: Capabilities | null | undefined;
  policy: PolicyName;
  soften: boolean;
  onPolicy: (policy: PolicyName) => void;
  onSoften: (soften: boolean) => void;
}

export function ModePicker({ caps, policy, soften, onPolicy, onSoften }: Props) {
  const { t } = useI18n();
  const softenId = useId();
  const allowSoften = allowsSoften(caps, policy);
  return (
    <>
      <fieldset className="modes">
        <legend>{t("mode.title")}</legend>
        {POLICIES.map((name) => (
          <label key={name} className={`mode${policy === name ? " selected" : ""}`}>
            <input
              type="radio"
              name="policy"
              value={name}
              checked={policy === name}
              onChange={() => onPolicy(name)}
            />
            <span className="mode-name">{t(`mode.${name}`)}</span>
            <span className="mode-desc">{t(`mode.${name}.desc`)}</span>
          </label>
        ))}
      </fieldset>

      <div className="soften">
        <input
          id={softenId}
          type="checkbox"
          checked={soften && allowSoften}
          disabled={!allowSoften}
          onChange={(e) => onSoften(e.target.checked)}
        />
        <label htmlFor={softenId}>
          <span>{t("soften.label")}</span>
          <small>{allowSoften ? t("soften.desc") : t("soften.disabled")}</small>
        </label>
      </div>
    </>
  );
}

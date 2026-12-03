import { useState } from "react";
import { displayPhone, formatInput, nationalDigits } from "../../js/ru-phone.js";

type PhoneProps = {
  name?: string;
  defaultValue?: string | null;
  value?: string;
  required?: boolean;
  disabled?: boolean;
  readOnly?: boolean;
  onValueChange?: (phone: string) => void;
};

export function PhoneInput({ name, defaultValue, value, onValueChange, ...props }: PhoneProps) {
  const [draft, setDraft] = useState(defaultValue ?? "");
  const phone = value ?? draft;
  const digits = nationalDigits(phone);
  const submitted = props.readOnly ? phone : digits ? "+7" + digits : "";
  return <>
    <input {...props} type="tel" autoComplete="tel" placeholder="+7 (___) ___-__-__"
      value={props.readOnly ? phone : displayPhone(phone)}
      pattern={String.raw`\+7 \([0-9]{3}\) [0-9]{3}-[0-9]{2}-[0-9]{2}`}
      title="Введите 10 цифр номера после +7"
      onChange={event => {
        formatInput(event.currentTarget);
        const national = nationalDigits(event.currentTarget.value);
        const next = national ? "+7" + national : "";
        setDraft(next);
        onValueChange?.(next);
      }} />
    {name && <input type="hidden" name={name} disabled={props.disabled} value={submitted} />}
  </>;
}

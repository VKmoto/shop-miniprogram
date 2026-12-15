import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import { CheckCircle } from "@phosphor-icons/react";
import { api, ApiRequestError } from "../../lib/api";
import { formatMoney, uuid } from "../../lib/format";
import { hapticNotify } from "../../lib/host";
import { useRouter } from "../../router";
import { useCart } from "../../state/cart";
import { useSession } from "../../state/session";
import { TopBar } from "../../components/TopBar";
import { Button } from "../../components/Button";
import { Field } from "../../components/Field";
import type { DeliveryOption, DeliveryPoint } from "../../lib/types";
import { DeliveryPointPicker } from "../../components/DeliveryPointPicker";
import { t } from "../../lib/i18n";

/** Варианты, у которых покупатель выбирает пункт выдачи кнопками. */
const POINT_KINDS = new Set(["pochta", "cdek", "fivepost"]);
/** Системный способ «Другое»: покупатель описывает адрес своими словами. */
const OTHER_ID = "__other";
interface FormState {
  name: string;
  phone: string;
  address: string;
  deliveryPhone: string;
  comment: string;
}

const initialForm: FormState = { name: "", phone: "", address: "", deliveryPhone: "", comment: "" };

const validators: Record<keyof FormState, (v: string) => string | null> = {
  name: (v) => (v.trim().length < 2 ? t("app.checkout_screen.111") : null),
  phone: (v) => (v.replace(/\D/g, "").length < 10 ? t("app.checkout_screen.112") : null),
  address: (v) => (v.trim().length < 5 ? t("app.checkout_screen.113") : null),
  deliveryPhone: (v) => (v.replace(/\D/g, "").length < 10 ? t("app.checkout_screen.112") : null),
  comment: () => null,
};

export function CheckoutScreen() {
  const router = useRouter();
  const { cart, clear } = useCart();
  const { me } = useSession();

  const [form, setForm] = useState<FormState>(initialForm);
  const [touched, setTouched] = useState<Record<keyof FormState, boolean>>({
    name: false,
    phone: false,
    address: false,
    deliveryPhone: false,
    comment: false,
  });
  const [optionId, setOptionId] = useState<string | undefined>(undefined);
  const [options, setOptions] = useState<DeliveryOption[]>([]);
  const [selectedPoint, setSelectedPoint] = useState<DeliveryPoint | null>(null);
  const [submitting, setSubmitting] = useState(false);
  // attempt_id is generated once per checkout screen and REUSED on retry so a
  // failed submit never creates a duplicate order.
  const [attemptId] = useState(() => uuid());
  const [submitError, setSubmitError] = useState<string | null>(null);

  // Delivery options are owner-configured; fetch is best-effort (picker hidden on error).
  useEffect(() => {
    let cancelled = false;
    api
      .deliveryOptions()
      .then((opts) => {
        if (!cancelled) setOptions(opts ?? []);
      })
      .catch(() => {
        /* optional — leave picker hidden */
      });
    return () => {
      cancelled = true;
    };
  }, []);

  // Телефон из прошлых заказов подставляем в оба поля (контактный и для
  // доставки). Покупатель всегда может исправить значение вручную; уже
  // введённый текст не перетираем.
  useEffect(() => {
    const last = (me?.last_phone || "").trim();
    if (!last) return;
    setForm((f) => ({
      ...f,
      phone: f.phone || last,
      deliveryPhone: f.deliveryPhone || last,
    }));
  }, [me]);

  const set = useCallback(
    (key: keyof FormState) => (v: string) => setForm((f) => ({ ...f, [key]: v })),
    [],
  );

  const fieldError = useCallback(
    (key: keyof FormState): string | undefined => {
      if (!touched[key]) return undefined;
      return validators[key](form[key]) ?? undefined;
    },
    [touched, form],
  );

  const selectedOption = useMemo(
    () => options.find((o) => o.id === optionId) ?? null,
    [options, optionId],
  );
  const pointMode = !!selectedOption && POINT_KINDS.has(selectedOption.kind ?? "text");
  const isOther = optionId === OTHER_ID;
  // Самовывоз: покупатель забирает сам — адрес доставки не нужен.
  const pickupMode = selectedOption?.kind === "pickup";
  // Адрес спрашиваем ТОЛЬКО когда он реально нужен: курьер/текстовый вариант
  // или «Другое». Раньше поле адреса стояло выше выбора способа и дублировалось
  // вторым полем внутри способа — приходилось вводить адрес дважды.
  const needsAddress = !pointMode && !pickupMode && (!!selectedOption || isOther);
  // Подписи полей адреса и телефона для текстовых способов доставки: владелица
  // может задать свои в настройках (например, для Озон), иначе — общие тексты.
  const addressLabel = isOther
    ? t("app.checkout_screen.125")
    : (selectedOption?.address_label?.trim() || t("app.checkout_screen.126"));
  const deliveryPhoneLabel =
    selectedOption?.phone_label?.trim() || t("app.checkout_screen.delivery_phone");

  const isValid = useMemo(() => {
    const keys: (keyof FormState)[] = needsAddress
      ? (["name", "phone", "address", "deliveryPhone", "comment"] as (keyof FormState)[])
      : (["name", "phone", "comment"] as (keyof FormState)[]);
    const fieldsOk = keys.every((k) => !validators[k](form[k]));
    // Способ обязателен; для ПВЗ нужна выбранная точка, для текстовых — адрес.
    let deliveryOk = false;
    if (pointMode) deliveryOk = selectedPoint !== null;
    else if (pickupMode) deliveryOk = true;
    else if (needsAddress) deliveryOk = validators.address(form.address) === null;
    return fieldsOk && deliveryOk;
  }, [form, pointMode, pickupMode, needsAddress, selectedPoint]);

  const onSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setTouched({ name: true, phone: true, address: true, deliveryPhone: true, comment: true });
    if (!isValid || submitting) return; // double-submit guard
    setSubmitting(true);
    setSubmitError(null);
    try {
      const res = await api.checkout(
        {
          name: form.name.trim(),
          phone: form.phone.trim(),
          // ПВЗ → адрес точки; самовывоз → адрес не нужен; иначе — поле адреса
          address:
            pointMode && selectedPoint
              ? selectedPoint.address
              : pickupMode
                ? t("app.data.70")
                : form.address.trim(),
          comment: form.comment.trim(),
          delivery_phone: needsAddress ? form.deliveryPhone.trim() : undefined,
          delivery_phone_label: needsAddress ? deliveryPhoneLabel : undefined,
          option_id: optionId,
          point: pointMode ? selectedPoint ?? undefined : undefined,
        },
        true,
        attemptId,
      );      hapticNotify("success");
      clear();
      router.navigate(`/order/${encodeURIComponent(res.order_number)}`, { replace: true });
    } catch (err) {
      hapticNotify("error");
      setSubmitError(err instanceof Error ? err.message : t("app.checkout_screen.114"));
      // A 4xx (e.g. out of stock) means the attempt was rejected — but we keep the
      // SAME attempt_id: the backend keys idempotency per attempt, so re-submitting
      // the identical payload is safe; a corrected payload is a new logical order and
      // the backend dedupes on attempt_id, so we generate a fresh one only on a
      // 4xx that explicitly indicates the attempt was consumed.
      if (err instanceof ApiRequestError && err.status >= 400 && err.status < 500) {
        // Leave attemptId unchanged: retrying the same attempt is the intended
        // idempotent behaviour (backend returns the original order_number).
      }
    } finally {
      setSubmitting(false);
    }
  };

  if (cart.items.length === 0 && !submitting) {
    return (
      <div className="screen">
        <TopBar title={t("app.checkout_screen.115")} back />
        <div className="screen__inner" style={{ paddingTop: 40, textAlign: "center" }}>
          <p className="muted">{t("app.checkout_screen.116")}</p>
          <div style={{ marginTop: 16 }}>
            <Button variant="secondary" onClick={() => router.navigate("/catalog")}>
              {t("app.cart_screen.97")}
            </Button>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="screen" style={{ paddingBottom: "calc(var(--safe-bottom) + 96px)" }}>
      <TopBar title={t("app.checkout_screen.115")} back />
      <form
        className="screen__inner stack"
        style={{ gap: 16, paddingTop: 12 }}
        onSubmit={onSubmit}
        noValidate
      >
        <div className="card stack" style={{ padding: 14, gap: 12 }}>
          <Field
            label={t("app.checkout_screen.117")}
            required
            value={form.name}
            onChange={set("name")}
            autoComplete="name"
            error={fieldError("name")}
            validate={validators.name}
            placeholder={t("app.checkout_screen.118")}
          />
          <Field
            label={t("app.checkout_screen.119")}
            required
            value={form.phone}
            onChange={set("phone")}
            inputMode="tel"
            autoComplete="tel"
            error={fieldError("phone")}
            validate={validators.phone}
            placeholder="+7 900 000-00-00"
          />
          <Field
            label={t("app.checkout_screen.120")}
            hint={t("app.checkout_screen.121")}
            value={form.comment}
            onChange={set("comment")}
            multiline
          />
        </div>

        <div className="card stack" style={{ padding: 14, gap: 8 }}>
          <div className="section-title" style={{ marginBottom: 4 }}>
            {t("app.checkout_screen.122")}
          </div>
          {options.map((opt) => {
            const activeOpt = optionId === opt.id;
            return (
              <button
                key={opt.id}
                type="button"
                className="pressable"
                onClick={() => {
                  setOptionId(activeOpt ? undefined : opt.id);
                  setSelectedPoint(null); // смена способа — ПВЗ пересобрать
                }}
                style={{
                  textAlign: "left",
                  padding: 12,
                  borderRadius: "var(--radius-sm)",
                  border: `1px solid ${activeOpt ? "var(--primary)" : "var(--border)"}`,
                  background: activeOpt
                    ? "color-mix(in srgb, var(--primary) 8%, var(--surface))"
                    : "var(--surface)",
                  cursor: "pointer",
                }}
              >
                <div className="row row--between">
                  <span style={{ fontWeight: 600 }}>{opt.label}</span>
                  {opt.approx_price ? (
                    <span className="price">{formatMoney(opt.approx_price)}</span>
                  ) : null}
                </div>
                {opt.note ? (
                  <div className="muted" style={{ fontSize: 13, marginTop: 2 }}>
                    {opt.note}
                  </div>
                ) : null}
              </button>
            );
          })}

          {/* Системный способ «Другое» — покупатель описывает адрес своими словами */}
          <button
            type="button"
            className="pressable"
            onClick={() => {
              setOptionId(isOther ? undefined : OTHER_ID);
              setSelectedPoint(null);
            }}
            style={{
              textAlign: "left",
              padding: 12,
              borderRadius: "var(--radius-sm)",
              border: `1px solid ${isOther ? "var(--primary)" : "var(--border)"}`,
              background: isOther
                ? "color-mix(in srgb, var(--primary) 8%, var(--surface))"
                : "var(--surface)",
              cursor: "pointer",
            }}
          >
            <div style={{ fontWeight: 600 }}>{t("app.checkout_screen.123")}</div>
            <div className="muted" style={{ fontSize: 13, marginTop: 2 }}>
              {t("app.checkout_screen.124")}
            </div>
          </button>

          {/* Адрес спрашиваем только для выбранного способа — одно поле на всех
              (раньше было первое поле сверху + второе внутри «Другое»). */}
          {needsAddress ? (
            <div style={{ borderTop: "1px solid var(--border)", marginTop: 4, paddingTop: 12 }}>
              <Field
                label={addressLabel}
                required
                multiline={isOther}
                value={form.address}
                onChange={set("address")}
                autoComplete="street-address"
                error={fieldError("address")}
                validate={validators.address}
                placeholder={
                  isOther
                    ? t("app.checkout_screen.127")
                    : t("app.checkout_screen.128")
                }
                hint={isOther ? t("app.checkout_screen.129") : undefined}
              />
              {/* Отдельный телефон для доставки: у Озон он может отличаться от
                  контактного (привязан к личному кабинету). Подпись задаётся
                  владелицей в настройках варианта доставки. */}
              <Field
                label={deliveryPhoneLabel}
                required
                value={form.deliveryPhone}
                onChange={set("deliveryPhone")}
                inputMode="tel"
                autoComplete="tel"
                error={fieldError("deliveryPhone")}
                validate={validators.deliveryPhone}
                placeholder="+7 900 000-00-00"
              />
            </div>
          ) : null}

          {pickupMode ? (
            <div
              className="muted"
              style={{ borderTop: "1px solid var(--border)", marginTop: 4, paddingTop: 12, fontSize: 13 }}
            >
              {t("app.checkout_screen.130")}
            </div>
          ) : null}

          {/* Для служб с сетью ПВЗ — выбор точки кнопками (решение владелицы) */}
          {pointMode && selectedOption ? (
            <div
              style={{
                borderTop: "1px solid var(--border)",
                marginTop: 4,
                paddingTop: 12,
              }}
            >
              <DeliveryPointPicker
                optionId={selectedOption.id}
                serviceLabel={selectedOption.label}
                value={selectedPoint}
                onSelect={setSelectedPoint}
              />
            </div>
          ) : null}
        </div>

        {/* Отдельного согласия на контакт не просим (решение владелицы, SPEC §6.4):
            покупатель сам ввёл телефон в форме → контакт открываем после одобрения. */}
        {submitError ? (
          <div role="alert" style={{ color: "var(--danger)", fontSize: 14 }}>
            {submitError}
          </div>
        ) : null}

        <div style={{ height: 4 }} />

        <div className="sticky-cta">
          <div className="sticky-cta__inner stack" style={{ gap: 8 }}>
            <div className="row row--between">
              <span className="muted">{t("app.checkout_screen.131")} {cart.items_count} {t("app.handlers.95")}</span>
              <span className="price" style={{ fontSize: 20 }}>
                {formatMoney(cart.total)}
              </span>
            </div>
            <Button
              type="submit"
              block
              size="lg"
              disabled={!isValid || submitting}
              loading={submitting}
              icon={<CheckCircle size={20} weight="bold" />}
            >
              {t("app.checkout_screen.132")}
            </Button>
          </div>
        </div>
      </form>
    </div>
  );
}

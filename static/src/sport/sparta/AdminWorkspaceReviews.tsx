import { useEffect, useState } from "react";
import { sportRequest } from "./admin-api";
import "./admin-workspace-reviews.css";

type Review = {
  id: number;
  author: string;
  rating: number;
  comment: string;
  admin_response: string | null;
  created_at?: string;
};

export default function AdminWorkspaceReviews({ slug }: { slug: string }) {
  const [reviews, setReviews] = useState<Review[] | null>(null);
  const [error, setError] = useState("");
  const [editing, setEditing] = useState<number | null>(null);
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    setReviews(null);
    setError("");
    sportRequest<Review[]>(slug, "/reviews", { signal: controller.signal })
      .then(setReviews)
      .catch((reason) => {
        if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : "Не удалось загрузить отзывы.");
      });
    return () => controller.abort();
  }, [slug]);

  async function saveReply(event: React.FormEvent<HTMLFormElement>, review: Review) {
    event.preventDefault();
    if (saving) return;
    const form = event.currentTarget;
    const answer = String(new FormData(form).get("answer") ?? "").trim();
    if (!answer) return;
    setSaving(true);
    setError("");
    setNotice("");
    try {
      const response = await sportRequest<{ admin_response: string }>(slug, `/reviews/${review.id}/reply`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ admin_response: answer }),
      });
      setReviews((previous) => previous?.map((item) => item.id === review.id
        ? { ...item, admin_response: response.admin_response }
        : item) ?? []);
      setEditing(null);
      setNotice("Ответ клуба сохранён.");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Не удалось сохранить ответ.");
    } finally {
      setSaving(false);
    }
  }

  return <section className="sport-workspace-reviews" aria-labelledby="sport-workspace-reviews-title">
    <header className="sport-workspace-reviews__header">
      <div>
        <h1 className="adm-h" id="sport-workspace-reviews-title">Отзывы</h1>
        <p className="admin-hint">Отзывы посетителей клуба и ответы команды.</p>
      </div>
      {reviews && reviews.length > 0 && <span className="sport-workspace-reviews__count">{reviews.length} {reviews.length === 1 ? "отзыв" : reviews.length < 5 ? "отзыва" : "отзывов"}</span>}
    </header>

    {error && <p className="sport-workspace-reviews__message" role="alert">{error}</p>}
    {notice && <p className="sport-workspace-reviews__message" role="status">{notice}</p>}
    {!error && !reviews && <p className="sport-workspace-reviews__state" role="status">Загружаем отзывы…</p>}
    {reviews?.length === 0 && <div className="sport-workspace-reviews__empty">
      <h2>Пока нет отзывов</h2>
      <p>Когда посетители оставят отзывы о клубе, они появятся здесь.</p>
    </div>}
    {!!reviews?.length && <ul className="sport-workspace-reviews__list" aria-label="Отзывы клуба">
      {reviews.map((review) => <li className="sport-workspace-review" key={review.id}>
        <article>
          <div className="sport-workspace-review__topline">
            <h2>{review.author}</h2>
            <span className="sport-workspace-review__rating" aria-label={`Оценка ${review.rating} из 5`}>{review.rating}<span aria-hidden="true"> / 5</span></span>
          </div>
          {review.created_at && <time className="sport-workspace-review__date" dateTime={review.created_at}>{new Date(review.created_at).toLocaleDateString("ru-RU", { day: "numeric", month: "long", year: "numeric" })}</time>}
          <p className="sport-workspace-review__comment">{review.comment}</p>
          {review.admin_response && editing !== review.id && <div className="sport-workspace-review__reply">
            <strong>Ответ клуба</strong>
            <p>{review.admin_response}</p>
          </div>}
          {editing === review.id ? <form className="sport-workspace-review__form" onSubmit={(event) => void saveReply(event, review)}>
            <label htmlFor={`review-answer-${review.id}`}>Ответ клуба</label>
            <textarea id={`review-answer-${review.id}`} name="answer" rows={4} maxLength={2000} required defaultValue={review.admin_response ?? ""} />
            <div className="sport-workspace-review__actions">
              <button className="btn btn-black" type="submit" disabled={saving}>{saving ? "Сохраняем…" : "Сохранить ответ"}</button>
              <button className="admin-secondary" type="button" disabled={saving} onClick={() => setEditing(null)}>Отмена</button>
            </div>
          </form> : <button className="sport-workspace-review__edit" type="button" onClick={() => { setEditing(review.id); setNotice(""); }}>
            {review.admin_response ? "Изменить ответ" : "Ответить"}
          </button>}
        </article>
      </li>)}
    </ul>}
  </section>;
}

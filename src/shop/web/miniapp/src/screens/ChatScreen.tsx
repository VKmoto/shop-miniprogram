import { orderNo } from "../lib/format";
import { ChatThread } from "../components/ChatThread";
import { TopBar } from "../components/TopBar";
import { t } from "../lib/i18n";

/** Отдельный экран чата заказа — для обеих сторон.

   Зачем отдельный экран: в карточке заказа чат был блоком высотой 46% экрана,
   и свайп по нему не листал страницу — под чатом оставались ещё пункты, до
   которых было не добраться. На своём экране ниже чата ничего нет, поэтому
   жест работает ожидаемо, а самому чату достаётся вся высота. */
export function ChatScreen({ number, me }: { number: string; me: "buyer" | "owner" }) {
  return (
    <div className="screen screen--chat">
      <TopBar title={t("app.chat_screen.160", { "0": orderNo(number) })} back />
      <div
        className="screen__inner"
        style={{
          flex: 1,
          minHeight: 0,
          display: "flex",
          flexDirection: "column",
          paddingTop: 12,
          paddingBottom: 0,
        }}
      >
        <ChatThread number={number} me={me} fill />
      </div>
    </div>
  );
}

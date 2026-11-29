export function TelegramPreview({ html }: { html: string }) {
  return (
    <div className="rounded-2xl bg-[#e7ebf0] p-3 dark:bg-[#17212b]">
      <div className="mx-auto max-w-md rounded-xl bg-white p-3 shadow-sm dark:bg-[#182533]">
        <div className="mb-2 flex items-center gap-2">
          <span className="grid h-8 w-8 place-items-center rounded-full bg-primary/15 text-xs font-semibold text-primary">
            M
          </span>
          <div>
            <p className="text-xs font-semibold">MANU</p>
            <p className="text-[10px] text-muted-foreground">канал</p>
          </div>
        </div>
        {html.trim() ? (
          <div
            className="text-[15px] leading-relaxed [&_a]:text-[#168acd] [&_a]:underline [&_blockquote]:my-2 [&_blockquote]:border-l-2 [&_blockquote]:border-primary/40 [&_blockquote]:pl-3 [&_code]:rounded [&_code]:bg-black/5 [&_code]:px-1 [&_code]:py-0.5 [&_code]:font-mono [&_code]:text-[13px] [&_h2]:mb-1 [&_h2]:text-lg [&_h2]:font-semibold [&_h3]:mb-1 [&_h3]:text-base [&_h3]:font-semibold [&_li]:ml-4 [&_ol]:my-1 [&_ol]:list-decimal [&_p]:mb-2 [&_pre]:my-2 [&_pre]:overflow-x-auto [&_pre]:rounded [&_pre]:bg-black/5 [&_pre]:p-2 [&_pre]:font-mono [&_pre]:text-[13px] [&_s]:line-through [&_strong]:font-semibold [&_u]:underline [&_ul]:my-1 [&_ul]:list-disc dark:bg-[#182533]"
            dangerouslySetInnerHTML={{ __html: html }}
          />
        ) : (
          <p className="text-sm text-muted-foreground">Предпросмотр появится здесь.</p>
        )}
      </div>
    </div>
  );
}

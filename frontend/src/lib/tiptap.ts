export interface TelegramEntity {
  type: string;
  offset: number;
  length: number;
  url?: string;
}

export interface EditorChange {
  doc: Record<string, unknown>;
  text: string;
  entities: TelegramEntity[];
  html: string;
}

interface PMMark {
  type: string;
  attrs?: Record<string, unknown>;
}

interface PMNode {
  type: string;
  text?: string;
  marks?: PMMark[];
  attrs?: Record<string, unknown>;
  content?: PMNode[];
}

const MARK_TYPES: Record<string, string> = {
  bold: "bold",
  italic: "italic",
  underline: "underline",
  strike: "strikethrough",
  code: "code",
  link: "text_link",
};

class Builder {
  text = "";
  entities: TelegramEntity[] = [];

  inline(node: PMNode): void {
    if (node.type === "text" && typeof node.text === "string") {
      const start = this.text.length;
      this.text += node.text;
      for (const mark of node.marks ?? []) {
        const type = MARK_TYPES[mark.type];
        if (!type || node.text.length === 0) continue;
        const entity: TelegramEntity = {
          type,
          offset: start,
          length: node.text.length,
        };
        if (type === "text_link") {
          const href = mark.attrs?.href;
          if (typeof href === "string") entity.url = href;
        }
        this.entities.push(entity);
      }
      return;
    }
    if (node.type === "hardBreak") {
      this.text += "\n";
      return;
    }
    for (const child of node.content ?? []) this.inline(child);
  }

  blockInline(node: PMNode): void {
    if (node.type === "paragraph") {
      this.inline(node);
      this.text += "\n";
      return;
    }
    this.block(node);
  }

  block(node: PMNode): void {
    switch (node.type) {
      case "paragraph":
        this.inline(node);
        this.text += "\n\n";
        break;
      case "heading": {
        const start = this.text.length;
        this.inline(node);
        this.entities.push({
          type: "bold",
          offset: start,
          length: this.text.length - start,
        });
        this.text += "\n\n";
        break;
      }
      case "bulletList":
      case "orderedList": {
        const ordered = node.type === "orderedList";
        (node.content ?? []).forEach((item, index) => {
          this.text += ordered ? `${index + 1}. ` : "• ";
          const paragraph = (item.content ?? []).find(
            (child) => child.type === "paragraph",
          );
          if (paragraph) this.inline(paragraph);
          else (item.content ?? []).forEach((child) => this.inline(child));
          this.text += "\n";
        });
        this.text += "\n";
        break;
      }
      case "blockquote": {
        const start = this.text.length;
        (node.content ?? []).forEach((child) => this.blockInline(child));
        const length = this.text.length - start;
        if (length > 0) {
          this.entities.push({ type: "blockquote", offset: start, length });
        }
        this.text += "\n";
        break;
      }
      case "codeBlock": {
        const start = this.text.length;
        const content = (node.content ?? [])
          .map((child) => child.text ?? "")
          .join("");
        this.text += content;
        this.entities.push({ type: "pre", offset: start, length: content.length });
        this.text += "\n\n";
        break;
      }
      case "horizontalRule":
        this.text += "———\n\n";
        break;
      default:
        (node.content ?? []).forEach((child) => this.block(child));
    }
  }
}

/**
 * Преобразует TipTap/ProseMirror JSON в plain text и Telegram-совместимые
 * entities. JavaScript-строки используют UTF-16, поэтому offset/length
 * совпадают с ожиданиями Telegram Bot API.
 */
export function tiptapToTelegram(doc: unknown): {
  text: string;
  entities: TelegramEntity[];
} {
  const builder = new Builder();
  const root = doc as PMNode | null;
  for (const child of root?.content ?? []) builder.block(child);
  return {
    text: builder.text.trimEnd(),
    entities: builder.entities.filter((entity) => entity.length > 0),
  };
}

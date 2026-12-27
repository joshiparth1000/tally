import * as Dialog from "@radix-ui/react-dialog";
import { ChevronRight, Menu, PanelLeft, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { primary, groups, secondary, path } from "./routes";

export function Brand() {
  return (
    <a className="brand" href="/">
      <img src="/tally.svg" width={38} height={38} alt="" />
      Tally
    </a>
  );
}

function Badge({ count }: { count: number }) {
  return count > 0 ? (
    <b aria-label={count + " outstanding"}>{count > 99 ? "99+" : count}</b>
  ) : null;
}
function Groups({ count }: { count: number }) {
  return (
    <>
      {groups.map(({ name, links }) => (
        <div key={name} className="nav-group" role="group" aria-label={name}>
          <div className="nav-label">{name}</div>
          {links.map(([url, label, Icon]) => {
            const external = url.startsWith("https:");
            return (
              <a
                key={url}
                href={url}
                aria-label={label}
                title={label}
                aria-current={path === url ? "page" : undefined}
                {...(external ? { target: "_blank", rel: "noreferrer" } : {})}
              >
                <Icon size={20} />
                <span>{label}</span>
                {url === "/exceptions" && <Badge count={count} />}
                {!external && <ChevronRight size={16} className="nav-arrow" />}
              </a>
            );
          })}
        </div>
      ))}
    </>
  );
}

function More({ count }: { count: number }) {
  const [open, set] = useState(false);
  const startY = useRef<number | null>(null);
  useEffect(() => {
    const wide = matchMedia("(min-width:821px)");
    const close = () => {
      if (wide.matches) set(false);
    };
    wide.addEventListener("change", close);
    return () => wide.removeEventListener("change", close);
  }, []);
  return (
    <Dialog.Root open={open} onOpenChange={set}>
      <Dialog.Trigger
        className="more-trigger"
        aria-current={
          secondary.some(([url]) => url === path) ? "true" : undefined
        }
      >
        <Menu size={21} />
        <span>More</span>
        <Badge count={count} />
      </Dialog.Trigger>
      <Dialog.Portal>
        <Dialog.Overlay className="shade" />
        <Dialog.Content className="more-sheet" aria-describedby={undefined}>
          <div
            className="sheet-head"
            onTouchStart={(e) => {
              startY.current =
                e.touches.length === 1 ? e.touches[0].clientY : null;
            }}
            onTouchEnd={(e) => {
              if (
                startY.current !== null &&
                e.changedTouches[0].clientY - startY.current > 60
              )
                set(false);
              startY.current = null;
            }}
          >
            <div className="line">
              <Dialog.Title>More</Dialog.Title>
              <Dialog.Close aria-label="Close menu">
                <X size={21} />
              </Dialog.Close>
            </div>
          </div>
          <nav aria-label="More destinations">
            <Groups count={count} />
          </nav>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
export function Navigation({
  compact,
  toggle,
  inbox,
  exceptions,
}: {
  compact: boolean;
  toggle: () => void;
  inbox: number;
  exceptions: number;
}) {
  return (
    <nav className="sidebar" aria-label="Main navigation">
      <div className="line">
        <Brand />
        <button
          aria-label="Toggle sidebar"
          aria-expanded={!compact}
          onClick={toggle}
        >
          <PanelLeft size={20} />
        </button>
      </div>
      <div className="nav">
        {primary.map(([url, name, Icon]) => (
          <a
            key={name}
            title={name}
            aria-label={name}
            href={url}
            aria-current={path === url ? "page" : undefined}
          >
            <Icon size={21} />
            <span>{name}</span>
            {url === "/inbox" && <Badge count={inbox} />}
          </a>
        ))}
        <More count={exceptions} />
      </div>
      <div className="secondary-nav">
        <Groups count={exceptions} />
      </div>
    </nav>
  );
}

import { memo, useEffect, useRef, useState } from 'react'
import {
  Check,
  MessageSquare,
  Pencil,
  RefreshCw,
  SquarePen,
  Trash2,
  X,
} from 'lucide-react'
import { formatRelativeTime } from '../lib/conversations.js'

const ConversationRow = memo(function ConversationRow({
  conversation,
  active,
  disabled,
  onSelect,
  onRename,
  onDelete,
}) {
  const [editing, setEditing] = useState(false)
  const [confirmingDelete, setConfirmingDelete] = useState(false)
  const [draftTitle, setDraftTitle] = useState(conversation.title)
  const [actionBusy, setActionBusy] = useState(false)
  const [actionError, setActionError] = useState('')
  const inputRef = useRef(null)

  useEffect(() => {
    if (editing && inputRef.current) {
      inputRef.current.focus()
      inputRef.current.select()
    }
  }, [editing])

  async function submitRename(event) {
    event?.preventDefault()
    const trimmed = draftTitle.trim()
    if (!trimmed) {
      setActionError('Title cannot be blank.')
      return
    }
    if (trimmed === conversation.title && conversation.custom_title) {
      setEditing(false)
      setActionError('')
      return
    }
    setActionBusy(true)
    setActionError('')
    try {
      await onRename(conversation.id, trimmed)
      setEditing(false)
    } catch (error) {
      setActionError(error?.message || 'Could not rename chat.')
    } finally {
      setActionBusy(false)
    }
  }

  async function confirmDelete() {
    setActionBusy(true)
    setActionError('')
    try {
      await onDelete(conversation.id)
      setConfirmingDelete(false)
    } catch (error) {
      setActionError(error?.message || 'Could not delete chat.')
      setActionBusy(false)
    }
  }

  const timeLabel = formatRelativeTime(
    conversation.last_activity_at ?? conversation.updated_at,
  )

  return (
    <li
      className={`group relative rounded-2xl border transition-all ${
        active
          ? 'border-[#e7bfa7] bg-white/95 shadow-[0_6px_18px_rgba(191,66,20,0.08)]'
          : 'border-transparent bg-transparent hover:border-[#e6dcd2] hover:bg-white/65'
      }`}
    >
      {editing ? (
        <form className="p-2" onSubmit={submitRename}>
          <input
            aria-label="Conversation title"
            className="w-full rounded-xl border border-[#dfcbbd] bg-white px-2.5 py-1.5 text-[12.5px] font-medium text-[#211b17] outline-none focus:border-[#d9521e]"
            disabled={actionBusy}
            maxLength={120}
            onChange={(event) => {
              setDraftTitle(event.target.value)
              if (actionError) setActionError('')
            }}
            onKeyDown={(event) => {
              if (event.key === 'Escape') {
                setEditing(false)
                setDraftTitle(conversation.title)
                setActionError('')
              }
            }}
            ref={inputRef}
            type="text"
            value={draftTitle}
          />
          {actionError && (
            <p className="mt-1 px-0.5 text-[11px] text-[#a5331d]" role="alert">
              {actionError}
            </p>
          )}
          <div className="mt-1.5 flex items-center justify-end gap-1">
            <button
              aria-label="Cancel rename"
              className="rounded-lg p-1 text-[#74675c] hover:bg-black/5 hover:text-[#211b17]"
              disabled={actionBusy}
              onClick={() => {
                setEditing(false)
                setDraftTitle(conversation.title)
                setActionError('')
              }}
              type="button"
            >
              <X aria-hidden="true" size={14} />
            </button>
            <button
              aria-label="Save title"
              className="rounded-lg bg-[#d9521e] p-1 text-white hover:bg-[#c04314] disabled:opacity-50"
              disabled={actionBusy}
              type="submit"
            >
              <Check aria-hidden="true" size={14} />
            </button>
          </div>
        </form>
      ) : confirmingDelete ? (
        <div className="p-2.5">
          <p className="text-[12px] font-medium leading-snug text-[#423730]">
            Delete this chat?
          </p>
          {actionError && (
            <p className="mt-1 text-[11px] text-[#a5331d]" role="alert">
              {actionError}
            </p>
          )}
          <div className="mt-2 flex items-center gap-1.5">
            <button
              className="flex-1 rounded-lg bg-[#b93820] px-2.5 py-1 text-[11.5px] font-semibold text-white hover:bg-[#9c2e19] disabled:opacity-50"
              disabled={actionBusy}
              onClick={confirmDelete}
              type="button"
            >
              {actionBusy ? 'Deleting…' : 'Delete'}
            </button>
            <button
              className="rounded-lg border border-[#ded3c9] bg-white px-2.5 py-1 text-[11.5px] font-medium text-[#52463e] hover:bg-[#f8f3ed]"
              disabled={actionBusy}
              onClick={() => {
                setConfirmingDelete(false)
                setActionError('')
              }}
              type="button"
            >
              Cancel
            </button>
          </div>
        </div>
      ) : (
        <div className="flex items-start gap-1 p-1.5">
          <button
            aria-current={active ? 'page' : undefined}
            className="flex min-w-0 flex-1 items-start gap-2 rounded-xl px-1.5 py-1.5 text-left"
            disabled={disabled}
            onClick={() => onSelect(conversation.id)}
            type="button"
          >
            <span
              aria-hidden="true"
              className={`mt-0.5 grid h-6 w-6 shrink-0 place-items-center rounded-lg ${
                active
                  ? 'bg-[#fff0e6] text-[#c04314]'
                  : 'bg-[#f1eae2] text-[#7c6e63] group-hover:bg-[#fce9dc] group-hover:text-[#b43f14]'
              }`}
            >
              <MessageSquare size={12.5} strokeWidth={2.2} />
            </span>
            <span className="min-w-0 flex-1">
              <span
                className={`block truncate text-[12.5px] leading-snug ${
                  active ? 'font-semibold text-[#211b17]' : 'font-medium text-[#3b312a]'
                }`}
              >
                {conversation.title}
              </span>
              <span className="mt-0.5 flex items-center gap-1.5 text-[10.5px] text-[#8a7c71]">
                {timeLabel && <span>{timeLabel}</span>}
                {conversation.has_pending_confirmation && (
                  <span className="rounded-full bg-[#fff1e6] px-1.5 py-px font-medium text-[#b83f12]">
                    Preview
                  </span>
                )}
              </span>
            </span>
          </button>

          <div
            className={`mt-1 flex shrink-0 items-center gap-0.5 pr-0.5 transition-opacity ${
              active
                ? 'opacity-100'
                : 'opacity-0 group-hover:opacity-100 focus-within:opacity-100'
            }`}
          >
            <button
              aria-label={`Rename ${conversation.title}`}
              className="rounded-lg p-1 text-[#827468] transition-colors hover:bg-black/5 hover:text-[#211b17]"
              disabled={disabled}
              onClick={() => {
                setDraftTitle(conversation.title)
                setActionError('')
                setConfirmingDelete(false)
                setEditing(true)
              }}
              title="Rename"
              type="button"
            >
              <Pencil aria-hidden="true" size={12.5} />
            </button>
            <button
              aria-label={`Delete ${conversation.title}`}
              className="rounded-lg p-1 text-[#827468] transition-colors hover:bg-[#feeae6] hover:text-[#a5331d]"
              disabled={disabled}
              onClick={() => {
                setActionError('')
                setEditing(false)
                setConfirmingDelete(true)
              }}
              title="Delete"
              type="button"
            >
              <Trash2 aria-hidden="true" size={12.5} />
            </button>
          </div>
        </div>
      )}
    </li>
  )
})

function SidebarBody({
  conversations,
  activeConversationId,
  loading,
  error,
  creating,
  busy,
  onNewChat,
  onSelectConversation,
  onRenameConversation,
  onDeleteConversation,
  onRetry,
  onCloseDrawer,
  isDrawer = false,
}) {
  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center justify-between gap-2 px-3.5 pb-2.5 pt-4">
        <div className="min-w-0">
          <h2 className="text-[12px] font-bold uppercase tracking-[0.08em] text-[#7a6c61]">
            Chats
          </h2>
        </div>
        {isDrawer && (
          <button
            aria-label="Close chat history"
            className="grid h-8 w-8 place-items-center rounded-full border border-[#e3d9cf] bg-white/80 text-[#4c4038] hover:bg-white"
            onClick={onCloseDrawer}
            type="button"
          >
            <X aria-hidden="true" size={15} />
          </button>
        )}
      </div>

      <div className="px-3 pb-3">
        <button
          className="saffron-btn flex w-full items-center justify-center gap-2 rounded-2xl px-3.5 py-2.5 text-[13px] font-semibold text-white disabled:opacity-55"
          disabled={creating}
          onClick={() => {
            onNewChat()
            if (isDrawer) onCloseDrawer?.()
          }}
          type="button"
        >
          <SquarePen aria-hidden="true" size={15} strokeWidth={2.2} />
          <span>{creating ? 'Creating…' : 'New chat'}</span>
        </button>
      </div>

      <div className="atelier-scroll min-h-0 flex-1 overflow-y-auto px-2.5 pb-4">
        {loading ? (
          <div aria-label="Loading conversations" className="space-y-2 px-1">
            {[0, 1, 2].map((index) => (
              <div
                className="h-12 animate-pulse rounded-2xl bg-[#efe7de]/85"
                key={index}
              />
            ))}
          </div>
        ) : error ? (
          <div
            className="mx-1 rounded-2xl border border-[#f2cec6] bg-[#fff4f1] p-3 text-center"
            role="alert"
          >
            <p className="text-[12px] leading-snug text-[#9c321c]">{error}</p>
            <button
              className="mt-2 inline-flex items-center gap-1.5 rounded-lg border border-[#e8bfb6] bg-white px-2.5 py-1 text-[11.5px] font-semibold text-[#9c321c] hover:bg-[#fff8f6]"
              onClick={onRetry}
              type="button"
            >
              <RefreshCw aria-hidden="true" size={12} />
              Retry
            </button>
          </div>
        ) : conversations.length === 0 ? (
          <div className="px-3 py-8 text-center">
            <div className="mx-auto mb-2.5 grid h-10 w-10 place-items-center rounded-2xl bg-[#f3ece3] text-[#9b8c80]">
              <MessageSquare aria-hidden="true" size={18} />
            </div>
            <p className="text-[12.5px] font-semibold text-[#473c34]">No chats yet</p>
            <p className="mt-1 text-[11.5px] leading-relaxed text-[#8a7c71]">
              Start a conversation to save your orders and preferences here.
            </p>
          </div>
        ) : (
          <ul aria-label="Previous conversations" className="space-y-1">
            {conversations.map((conversation) => (
              <ConversationRow
                active={conversation.id === activeConversationId}
                conversation={conversation}
                disabled={busy && conversation.id === activeConversationId}
                key={conversation.id}
                onDelete={onDeleteConversation}
                onRename={onRenameConversation}
                onSelect={(id) => {
                  onSelectConversation(id)
                  if (isDrawer) onCloseDrawer?.()
                }}
              />
            ))}
          </ul>
        )}
      </div>
    </div>
  )
}

function ConversationSidebar({ isDrawer = false, onCloseDrawer, ...props }) {
  if (isDrawer) {
    return (
      <div className="fixed inset-0 z-40 flex lg:hidden">
        <button
          aria-label="Close chat history overlay"
          className="absolute inset-0 bg-[#211b17]/30 backdrop-blur-[2px]"
          onClick={onCloseDrawer}
          type="button"
        />
        <aside
          aria-label="Chat history"
          className="glass-surface relative z-10 flex h-full w-[min(300px,84vw)] flex-col border-r border-white/80"
        >
          <SidebarBody isDrawer onCloseDrawer={onCloseDrawer} {...props} />
        </aside>
      </div>
    )
  }

  return (
    <aside
      aria-label="Chat history"
      className="hidden min-h-0 flex-col border-r border-[#e4d9cf]/70 bg-[#fdf9f4]/65 backdrop-blur-xl lg:flex"
    >
      <SidebarBody {...props} />
    </aside>
  )
}

export default ConversationSidebar

import type { Message } from '../types.js'

export type WeFlowMessageType =
  | 'text' | 'image' | 'voice' | 'card' | 'video' | 'emoji'
  | 'location' | 'link' | 'call' | 'system' | 'quote' | 'other'

const MESSAGE_TYPE_NAMES: Record<number, WeFlowMessageType> = {
  1: 'text',
  3: 'image',
  34: 'voice',
  42: 'card',
  43: 'video',
  47: 'emoji',
  48: 'location',
  49: 'link',
  50: 'call',
  10000: 'system',
  10002: 'quote',
}

export interface WeFlowMessageEnvelope {
  schema: 'weflow-message/v1'
  source: 'weflow-cli'
  generatedAt: string
  coverage?: WeFlowMessageCoverage
  messages: Array<Message & { messageType: WeFlowMessageType }>
}

export interface WeFlowMessageCoverage {
  requestedFrom?: number
  requestedTo?: number
  requestedLimit: number
  returned: number
  mayHaveMore: boolean
  oldestCreateTime?: number
  newestCreateTime?: number
}

const APPMSG_BASE = 49
const TWO_32 = 2 ** 32

/**
 * 4.x 把 appmsg 子类型编进高 32 位：`localType = apptype * 2**32 + 49`
 * （合并转发 81604378673 = 19 * 2**32 + 49）。只按原值查表的话，这一整族都会落成
 * 'other'——引用被当成未知，合并转发也是。这里按低 32 位归族，引用（57）单列。
 * 不能用 `& 0xFFFFFFFF`：JS 位运算会先截到 32 位有符号整数。
 */
export function weFlowMessageType(localType: number): WeFlowMessageType {
  const direct = MESSAGE_TYPE_NAMES[localType]
  if (direct) return direct
  if (Number.isFinite(localType) && localType > TWO_32 && localType % TWO_32 === APPMSG_BASE) {
    return Math.floor(localType / TWO_32) === 57 ? 'quote' : 'link'
  }
  return 'other'
}

export function toWeFlowMessages(messages: Message[]): WeFlowMessageEnvelope['messages'] {
  return messages.map((message) => ({
    ...message,
    messageType: weFlowMessageType(message.localType),
  }))
}

export function createWeFlowEnvelope(
  messages: Message[],
  generatedAt = new Date().toISOString(),
  coverage?: Omit<WeFlowMessageCoverage, 'returned' | 'oldestCreateTime' | 'newestCreateTime' | 'mayHaveMore'>,
): WeFlowMessageEnvelope {
  let oldestCreateTime: number | undefined
  let newestCreateTime: number | undefined
  for (const message of messages) {
    const timestamp = Number(message.createTime)
    if (!Number.isFinite(timestamp)) continue
    oldestCreateTime = oldestCreateTime === undefined ? timestamp : Math.min(oldestCreateTime, timestamp)
    newestCreateTime = newestCreateTime === undefined ? timestamp : Math.max(newestCreateTime, timestamp)
  }
  const result: WeFlowMessageEnvelope = {
    schema: 'weflow-message/v1',
    source: 'weflow-cli',
    generatedAt,
    messages: toWeFlowMessages(messages),
  }
  if (coverage) {
    result.coverage = {
      ...coverage,
      returned: messages.length,
      mayHaveMore: coverage.requestedLimit > 0 && messages.length >= coverage.requestedLimit,
      ...(oldestCreateTime !== undefined ? {
        oldestCreateTime,
        newestCreateTime,
      } : {}),
    }
  }
  return result
}

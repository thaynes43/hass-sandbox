import { clockText, type Entry } from './view-model.ts'

/** What else the gateway says about an entry, line by line. Only a time of day depends on the clock here. */
export const attributeRows = ({ facts = [] }: Entry, now: number) =>
  facts.map(([name, value, time]): [name: string, value: string] => [name, time && clockText(value, now) || value])

import type { Component } from 'svelte'
import type { RouteKind } from '../core/router.ts'
import GroupCard from '../views/GroupCard.svelte'
import Home from '../views/Home.svelte'
import Room from '../views/Room.svelte'
import RoomBank from '../views/RoomBank.svelte'

/** Every module receives the stable ID of the slot it is mounted in. */
export type ModuleComponent = Component<{ slotId: string }>
export type ModuleLoader = () => Promise<{ default: ModuleComponent }>

const ready = (component: ModuleComponent): ModuleLoader => () => Promise.resolve({ default: component })

/**
 * Home and the rooms are what the display is for, so they ship in the entry
 * chunk and never wait on a second request. Diagnostics loads on demand.
 */
export const ROUTE_MODULES: Record<RouteKind, ModuleLoader> = {
  home: ready(Home),
  room: ready(Room),
  diagnostics: () => import('../views/Diagnostics.svelte'),
}

/** Slot features, by stable feature ID. Each has its own loader and its own boundary. */
export const FEATURE_MODULES: Record<string, ModuleLoader> = {
  'home.group': ready(GroupCard),
  'room.group': ready(RoomBank),
  'diagnostics.fault-drill': () => import('../views/FaultDrill.svelte'),
}

export function featureLoader(featureId: string): ModuleLoader {
  return FEATURE_MODULES[featureId] ?? (() => Promise.reject(new Error('unknown feature')))
}

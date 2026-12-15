import { render, screen, act } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useNearViewportActivation } from './useNearViewportActivation';

function Probe({ onHook, rootMargin }) {
  const hook = useNearViewportActivation({ rootMargin });
  onHook(hook);
  return (
    <div ref={hook.ref} data-testid="probe">
      {hook.activated ? 'active' : 'idle'}
      {hook.manualFallback ? (
        <button type="button" onClick={hook.activate}>
          Load panel
        </button>
      ) : null}
    </div>
  );
}

describe('useNearViewportActivation', () => {
  let OriginalIO;

  beforeEach(() => {
    OriginalIO = globalThis.IntersectionObserver;
  });

  afterEach(() => {
    if (OriginalIO === undefined) {
      delete globalThis.IntersectionObserver;
    } else {
      globalThis.IntersectionObserver = OriginalIO;
    }
  });

  it('falls back to manual activation when IntersectionObserver is missing', () => {
    delete globalThis.IntersectionObserver;
    let latest;
    render(<Probe onHook={(hook) => { latest = hook; }} />);

    expect(screen.getByTestId('probe')).toHaveTextContent('idle');
    expect(latest.manualFallback).toBe(true);
    expect(latest.activated).toBe(false);

    act(() => {
      latest.activate();
    });
    expect(screen.getByTestId('probe')).toHaveTextContent('active');
  });

  it('activates when the observer reports intersection and does not eager-activate', () => {
    const observe = vi.fn();
    const disconnect = vi.fn();
    let storedCallback;
    globalThis.IntersectionObserver = vi.fn((callback) => {
      storedCallback = callback;
      return { observe, unobserve: vi.fn(), disconnect };
    });

    let latest;
    render(
      <Probe
        rootMargin="80px 0px"
        onHook={(hook) => {
          latest = hook;
        }}
      />
    );

    expect(latest.activated).toBe(false);
    expect(latest.manualFallback).toBe(false);
    expect(globalThis.IntersectionObserver).toHaveBeenCalledWith(
      expect.any(Function),
      expect.objectContaining({ rootMargin: '80px 0px', threshold: 0 })
    );
    expect(observe).toHaveBeenCalled();

    act(() => {
      storedCallback([{ isIntersecting: false, target: screen.getByTestId('probe') }]);
    });
    expect(latest.activated).toBe(false);

    act(() => {
      storedCallback([{ isIntersecting: true, target: screen.getByTestId('probe') }]);
    });
    expect(screen.getByTestId('probe')).toHaveTextContent('active');
  });
});

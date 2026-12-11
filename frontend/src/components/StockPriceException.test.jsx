import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { vi, it, expect } from 'vitest';
import StockPriceException from './StockPriceException';
import { acceptStockPriceException } from '../api';
vi.mock('../api', () => ({ acceptStockPriceException: vi.fn() }));
it('requires a reason and keeps a rejected stale review visible', async () => {
  acceptStockPriceException.mockRejectedValue(new Error('Refresh before reviewing'));
  render(<StockPriceException transaction={{id:4,stock_price_check:{status:'price_mismatch',revision:'pinned'}}} />);
  const button = screen.getByRole('button');
  expect(button).toBeDisabled();
  fireEvent.change(screen.getByLabelText('Statement-price review reason'), {target:{value:'Confirmed statement'}});
  fireEvent.click(button);
  await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('Refresh before reviewing'));
  expect(screen.getByLabelText('Statement-price review reason')).toHaveValue('Confirmed statement');
  expect(acceptStockPriceException).toHaveBeenCalledWith(4,{revision:'pinned',reason:'Confirmed statement'});
});

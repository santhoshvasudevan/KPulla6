import {render,screen} from '@testing-library/react';
import {describe,it,expect} from 'vitest';
import StockPriceCheck from './StockPriceCheck';
describe('Stock price result',()=>{
 it('shows backend mismatch and retains reference provenance',()=>{
  render(<StockPriceCheck check={{status:'price_mismatch',reason:'outside_low_high',recorded_price:'15',reference:{date:'2026-03-01',listing:'NYSE:U',currency:'USD',session:'REGULAR',adjustment_basis:'TRADE_DATE_UNADJUSTED',open:'9',high:'12',low:'8',close:'11',source:'synthetic',fetched_at:'2026-03-02'}}}/>);
  expect(screen.getByRole('status')).toHaveTextContent('Price mismatch');
  expect(screen.getByText(/Open 9/)).toHaveTextContent('High 12 · Low 8');
  expect(screen.getByText(/Source synthetic/)).toBeInTheDocument();
 });
 it('does not present incompatible data as within range',()=>{
  render(<StockPriceCheck check={{status:'unavailable',reason:'incompatible_adjustment_basis',recorded_price:'10'}}/>);
  expect(screen.getByRole('status')).toHaveTextContent('Verification unavailable');
  expect(screen.queryByText('Within range')).not.toBeInTheDocument();
 });
});

import {render, screen} from '@testing-library/react';
import {describe,it,expect} from 'vitest';
import PendingValuationNotice from './PendingValuationNotice';
describe('Pending valuation disclosure',()=>{
 it('labels the supported source/date and keeps estimates distinct from cash',()=>{
  render(<PendingValuationNotice currency="EUR" report={{status:'estimated',estimated:true,profit_status:'partial',items:[{id:1,display_value:40,basis:'cached_nav_estimate',as_of:'2026-03-01'}]}}/>);
  expect(screen.getByText('Current Value includes an estimated receivable.')).toBeInTheDocument();
  expect(screen.getByText(/Estimated from cached NAV/)).toHaveTextContent('as of 2026-03-01');
  expect(screen.getByText(/not spendable cash/)).toBeInTheDocument();
 });
 it('keeps verification distinct from awaiting receipt after cash arrives',()=>{
  render(<PendingValuationNotice currency="EUR" report={{status:'verified',profit_status:'partial',items:[]}}/>);
  expect(screen.getByText('Redemption cash has been received; final transaction details remain under review.')).toBeInTheDocument();
  expect(screen.queryByText(/Statement-supported receivables/)).not.toBeInTheDocument();
  expect(screen.queryByText(/Awaiting receipt/)).not.toBeInTheDocument();
 });
 it('does not present an unknown amount as zero',()=>{
  render(<PendingValuationNotice currency="EUR" report={{status:'unavailable',items:[{id:1,display_value:null,basis:'unavailable'}]}}/>);
  expect(screen.getByText(/Current Value is unavailable/)).toBeInTheDocument();
  expect(screen.getByText(/Redemption 1:/)).toHaveTextContent('Unavailable');
  expect(screen.queryByText(/€0.00/)).not.toBeInTheDocument();
 });
});

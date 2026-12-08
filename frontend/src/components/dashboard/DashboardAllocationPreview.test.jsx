import { render, screen } from '@testing-library/react';
import { it, expect } from 'vitest';
import DashboardAllocationPreview from './DashboardAllocationPreview';
it('does not invent weights when pending value makes backend percentages unavailable', () => {
  render(<DashboardAllocationPreview total={100} buckets={[
    {label:'Equity',value:100,percentage:null},
    {label:'Pending',value:null,percentage:null},
  ]} />);
  expect(screen.queryByText('100.0%')).not.toBeInTheDocument();
  expect(screen.getAllByText('—')).toHaveLength(2);
  expect(screen.getByText('Unavailable')).toBeInTheDocument();
});
